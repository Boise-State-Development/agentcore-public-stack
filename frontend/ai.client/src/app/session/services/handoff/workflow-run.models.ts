/**
 * Workflow runs, step 1 (docs/specs/workflow-runs.md §4, §9, §19 PR-W.1 "Built"). Shapes mirror
 * app-api's `apis.shared.handoff.runs` and `/sessions/{id}/workflow-runs`.
 *
 * A step is an ordinary `mention` handoff row with a `runId` and `stepId`, so once it starts it is
 * a `HandoffView` like any other. These types cover what is new: the run, its sheet, and its queue.
 */

import { WorkflowDocument, WorkflowRef, WorkflowRunSource } from '../../../services/workflows/workflow.models';
import { FolderAttachmentData } from '../models/message.model';
import { WorkflowFieldSetView, WorkflowStepPin } from '../../../services/workflows/workflow.models';
import { HandoffBrief, HandoffView, ShareableFile, TurnsCovered } from './handoff.models';

/** Agents in one run (`WORKFLOW_RUN_MAX_STEPS`). The composer refuses a ninth mention. */
export const MAX_RUN_STEPS = 8;

/** Steps started at once when the run row carries no limits (`WORKFLOW_RUN_CONCURRENCY`). */
export const DEFAULT_RUN_CONCURRENCY = 4;

export type WorkflowRunStatus = 'open' | 'approved' | 'dismissed' | 'stopped' | 'abandoned';

export interface WorkflowRunLimits {
  maxSteps: number;
  concurrency: number;
}

/**
 * An Agent step; a prompt step, one model call with no Agent and no conversation (§21.3); or a
 * checklist step, one model call per field set, with no Agent and no conversation (§22.3).
 */
export type WorkflowRunStepKind = 'agent' | 'prompt' | 'checklist';

/** A model step's kind, as the run's create response, the sheet and the queue carry it. */
export type WorkflowModelStepKind = 'prompt' | 'checklist';

/** Where a checklist value's quote was found: the unit the document has, and how sure. */
export interface ChecklistLocator {
  kind: string;
  value: number;
  precision: string;
}

/** One field of one checklist set, as `WFCHK#` rows carry it (`ChecklistField`). */
export interface ChecklistFieldView {
  name: string;
  title?: string;
  type?: string;
  /** Null when the document didn't answer it. */
  value?: string | null;
  state: string;
  method?: string;
  quote?: string | null;
  locator?: ChecklistLocator | null;
}

/**
 * One field set a checklist step ran (`ChecklistSetRow`, a `WFCHK#` row, §22.3): its values with
 * their quotes and provenance states, or `status: error` with why, when the set failed on its own.
 */
export interface ChecklistSetView {
  runId: string;
  stepId: string;
  fieldSet: string;
  setIndex: number;
  fieldSetTitle?: string;
  fieldSetVersion?: string;
  modelId?: string;
  status: 'done' | 'error';
  error?: string | null;
  fields: ChecklistFieldView[];
  quotesOmitted?: boolean;
  createdAt?: string;
}

/** A step as the run holds it, with its handoff row's current view (`null` when the row is gone). */
export interface WorkflowRunStepView {
  stepId: string;
  handoffId: string;
  /** Absent on an Agent step (and on every step of a run written before prompt steps). */
  kind?: WorkflowRunStepKind;
  /** Empty on a prompt step. */
  agentId: string;
  /** A prompt step's model's display name. */
  agentName: string;
  /** A prompt or checklist step's model. */
  modelId?: string;
  /** A checklist step's field sets, in the order it runs them (§22.3). */
  fieldSets?: string[];
  /**
   * A checklist step's `WFCHK#` rows, one per set it has run, in its order: `[]` while none has,
   * absent on every other kind of step (§22.3).
   */
  checklist?: ChecklistSetView[];
  request: string;
  removed: boolean;
  /** The saved workflow's name for this step (PR-D.2); absent for a run of mentions. */
  stepName?: string;
  /**
   * A saved workflow's Agent step: with version pinning on, the version the step runs for
   * everyone (workflow-designer §23.3), absent when the step records none; with it off, the
   * Agent's published version when the run was created, a label only (PR-D.2).
   */
  agentVersion?: number;
  /**
   * The other steps this step reads, by `stepName` (PR-D.5a). It starts once each has settled, and
   * its first message carries their results. Absent on a run of mentions and on a step reading none.
   * A prompt step's also keeps its inputs first (`request`, `files`), since it gets each only when
   * it reads it; `readStepsOf` skips them.
   */
  reads?: string[];
  handoff?: HandoffView | null;
}

/** `GET …/workflow-runs/{runId}` and each entry of `workflowRuns` on `GET /messages`. */
export interface WorkflowRunView {
  runId: string;
  sessionId: string;
  status: WorkflowRunStatus;
  request: string;
  steps: WorkflowRunStepView[];
  fileIds: string[];
  limits: WorkflowRunLimits;
  sourceMessageIndex: number;
  createdAt: string;
  updatedAt: string;
  approvedAt?: string;
  resultDeliveryId?: string;
  /** The card as the user reviewed it, kept at approval (PR-W.4b); absent on runs approved before. */
  card?: WorkflowRunCard;
  /** The saved workflow it was started from (PR-D.2); absent for a run of mentions. */
  workflow?: WorkflowRunSourceView;
}

/**
 * The saved workflow on a run's row, with what D.5a and D.5b added: written only when set, so a
 * run of a card workflow from before reads as it did.
 */
export interface WorkflowRunSourceView extends WorkflowRunSource {
  /** The steps the Result takes, by `stepName` (PR-D.5a); absent means every kept step. */
  resultReads?: string[];
  /** `merge` when the Result merges (PR-D.5b); absent means one card. */
  resultMode?: 'card' | 'merge';
  /** What the one merge turn asks the source conversation's model (PR-D.5b), with `resultMode: 'merge'`. */
  resultInstruction?: string;
}

/**
 * The context card every step of a run is sent with, as reviewed: its text (normalized and capped
 * as the Runtime caps a card), or removed. On `…/approve`, and on the run row from then on.
 */
export interface WorkflowRunCard {
  text?: string;
  removed: boolean;
}

/** One step of `POST /sessions/{id}/workflow-runs`, with what pricing its first turn needs. */
export interface CreatedRunStep {
  stepId: string;
  handoffId: string;
  /** `prompt` for a prompt step, `checklist` for a checklist step; absent for an Agent step. */
  kind?: WorkflowModelStepKind;
  /** Empty on a prompt or checklist step. */
  agentId: string;
  /** A prompt or checklist step's model's display name. */
  agentName: string;
  request: string;
  /** A prompt step gets no card, so its prompt is its instruction alone; a checklist step's is its guidance. */
  prompt: string;
  /** A checklist step's field sets, each as the skill holds it now, with its field count. */
  fieldSets?: WorkflowFieldSetView[];
  /** Model calls the step makes: one per field set on a checklist step, one on a prompt step. */
  calls?: number;
  /** The Agent's own model, or a prompt step's. Absent when an Agent names none: it runs on the send's model. */
  modelId?: string;
  /** `modelId`'s catalog input rate, USD per million tokens. */
  inputPricePerMillionTokens?: number;
  /**
   * A prompt or checklist step: whether its calls put a cachePoint after the run's documents, so
   * the first call of its kind on its model writes them to the cache and the rest read them.
   * Absent on an Agent step.
   */
  cachesDocuments?: boolean;
  /** `modelId`'s catalog cache rates on a prompt or checklist step; absent when the row has none. */
  cacheWritePricePerMillionTokens?: number;
  cacheReadPricePerMillionTokens?: number;
  /**
   * The version a pinned step runs (workflow-designer §23.3), exactly its `HANDOFF#` row's: what
   * its first turn sends as `handoff_context.agentVersion`. Absent while unpinned.
   */
  agentVersion?: number;
}

/** `POST /sessions/{id}/workflow-runs`: the run, the one card every step gets, and each step. */
export interface CreateWorkflowRunResponse {
  run: WorkflowRunView;
  excerpt: string;
  excerptHash: string;
  excerptTokens: number;
  turnsCovered?: TurnsCovered;
  contextBlock: string;
  sourceMessageIndex: number;
  sourceTitle: string;
  steps: CreatedRunStep[];
}

/** One Agent the composer mentioned, in the order the user mentioned them. */
export interface RunDraftAgent {
  agentId: string;
  agentName: string;
  emoji?: string;
  iconUrl?: string;
}

/** What the user mentioned and typed, carried from the composer into the run sheet. */
export interface RunDraft {
  agents: RunDraftAgent[];
  /** What the user typed, minus every mention. */
  request: string;
  fileUploadIds?: string[];
  invokedSkillIds?: string[];
  folders?: FolderAttachmentData[];
  /** The source conversation's bound Agent: the brief is asked with a turn's own body (§4.5.1). */
  sourceAssistantId?: string;
  /**
   * A saved workflow's sheet (workflow-designer.md §8.3, PR-D.2): the run is created from the
   * workflow's file on the server, not from `agents`, which only name the steps while it loads.
   */
  workflow?: RunDraftWorkflow;
}

/** The saved workflow a sheet starts, as `GET /workflows/{skillId}/{name}` gave it. */
export interface RunDraftWorkflow {
  ref: WorkflowRef;
  document: WorkflowDocument;
}

/** One step on the sheet. */
export interface RunReviewStep {
  stepId: string;
  handoffId: string;
  /**
   * A prompt step (§21.3): one model call over the run's files, with no Agent and no card. A
   * checklist step (§22.3): one call per field set, the same way.
   */
  kind?: WorkflowModelStepKind;
  agentId: string;
  /** A prompt or checklist step's model's display name. */
  agentName: string;
  /** This step's own request, once its Edit was used; `null` while it follows the shared one. */
  ownRequest: string | null;
  removed: boolean;
  modelId?: string;
  inputPricePerMillionTokens?: number;
  /** A prompt or checklist step's cache facts, as run create gave them, for the estimate. */
  cachesDocuments?: boolean;
  cacheWritePricePerMillionTokens?: number;
  cacheReadPricePerMillionTokens?: number;
  /** A checklist step's field sets, each as the skill holds it now (§22.3). */
  fieldSets?: WorkflowFieldSetView[];
  /** A saved workflow's step (PR-D.2): its name in the file and its Agent as the starter sees it. */
  workflowStep?: RunReviewWorkflowStep;
}

/** What the sheet says about one of a saved workflow's steps (§10, §11). */
export interface RunReviewWorkflowStep {
  name: string;
  /** Other steps' names this step reads (from D.5a; none can be started before then). */
  readsSteps: string[];
  /** The step gets the run's files. Every Agent step does; a prompt step only when it reads `files`. */
  readsFiles: boolean;
  /** Why the starter can't run it, in the sheet's words, when `unavailable`. */
  unavailableReason?: string;
  /** The starter can't use the Agent: Start stays off until the step is removed. */
  unavailable: boolean;
  /** The Agent's published version moved since the step recorded it. */
  changed: boolean;
  publishedVersion?: number;
  /** The starter owns the Agent, so their run uses its draft. */
  runsDraft: boolean;
  /**
   * The version the step runs for everyone (workflow-designer §23.3), while
   * `features.agentVersionPinning` is on and the server judged one. A Use version for this run
   * only shows here as the version it chose, runnable and with nothing more to offer.
   */
  pin?: WorkflowStepPin;
  /** The pin is the starter's Use version for this run only, not the file's. */
  pinForThisRun?: boolean;
}

/**
 * The run sheet's state for one source conversation (at most one per thread).
 *
 * `blocked` is a saved workflow's sheet before its run exists: a step the starter can't run is
 * listed with why, and the run is created once every such step is removed (§20.1).
 */
export interface RunReview {
  draft: RunDraft;
  phase: 'loading' | 'blocked' | 'ready' | 'starting' | 'error';
  error?: string;
  created?: CreateWorkflowRunResponse;
  /** The shared request, every step's until it has its own. */
  request: string;
  steps: RunReviewStep[];
  /** The one card every step receives (editable). */
  card: string;
  cardRemoved: boolean;
  brief?: HandoffBrief;
  files?: RunShareableFile[];
  /** The listed files every step shares, in list order. */
  fileIds: string[];
  /** A saved workflow's sheet: the document as it now stands (Mark as reviewed rewrites it). */
  workflow?: RunDraftWorkflow;
  /** Steps of the saved workflow removed before its run was created, with what read them. */
  removedSteps?: string[];
  /** The step whose Mark as reviewed (or Use version) is being saved. */
  reviewingStep?: string;
  /**
   * Use version for this run only (§23.2), by step name: someone who can't edit the workflow
   * moves a pinned step to the Agent's current published version. Sent as run create's
   * `workflow.useVersions`; never written to the file.
   */
  useVersions?: Record<string, number>;
}

/** A file the run sheet lists, with the token count `GET /files` gives a prepared document. */
export interface RunShareableFile extends ShareableFile {
  /** Model-neutral (`facts_tokens` with no model); `null` until prepared, and for a reference row. */
  estimatedTokens?: number | null;
  /** What the estimate prices: the text, and a PDF's page images (`estimateFile`). */
  textTokens?: number | null;
  pageImageTokens?: number | null;
  pages?: number | null;
}

/**
 * What every step of an approved run is sent with, held by the queue. A reload rebuilds it from
 * the run row (its files and its card as reviewed), so any browser can start the steps left.
 */
export interface RunEnvelope {
  runId: string;
  sourceSessionId: string;
  sourceTitle: string;
  sourceMessageIndex: number;
  excerptTokens: number;
  turnsCovered?: TurnsCovered;
  /** The card as reviewed; absent when the user removed it. */
  contextText?: string;
  fileIds: string[];
  filesUnticked: number;
  fileUploadIds?: string[];
  invokedSkillIds?: string[];
  folders?: FolderAttachmentData[];
  concurrency: number;
}

/** One step the queue starts. */
export interface RunStepLaunch {
  stepId: string;
  handoffId: string;
  /**
   * `prompt` for a prompt step (§21.3), `checklist` for a checklist step (§22.3): the queue sends
   * the run's ready model steps together on one `workflow_prompt` invocation, never through a
   * handoff's send. Absent for an Agent step.
   */
  kind?: WorkflowModelStepKind;
  agentId: string;
  agentName: string;
  modelId?: string;
  request: string;
  /**
   * Handoff ids of the steps this one reads (PR-D.5a). The queue starts it only once each has
   * settled, and sends the message `…/prepare` renders. Empty or absent: it starts as step 1's do.
   */
  reads?: string[];
  /** A pinned Agent step's version (workflow-designer §23.3), sent on its first turn. */
  agentVersion?: number;
}

/** `POST …/workflow-runs/{runId}/steps/{stepId}/prepare` (PR-D.5a). */
export interface PrepareRunStepResponse {
  stepId: string;
  /** What the step's send carries: the read steps' results as delivery blocks, then its request. */
  message: string;
  readsBlock: string;
  parts: { stepId: string; stepName?: string; agentName: string; status: 'done' | 'stopped' }[];
}
