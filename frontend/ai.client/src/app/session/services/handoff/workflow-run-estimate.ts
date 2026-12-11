/**
 * The run sheet's estimate (docs/specs/workflow-runs.md §4, §11): what the steps are sent to start,
 * priced as the model bills it. Input only: what a step writes back is not counted (on the dev run
 * of 2026-12-01 it was 42% of the bill), nor a system prompt, tools, or the results a step reads
 * from other steps, so the line says "estimate" and what it leaves out. Pure, so the sheet and its
 * spec price a run the same way.
 *
 * **A document** costs each model its text at that model's tokenizer factor, plus a native PDF's
 * page images (`documentTokens`), the Runtime's own count (`tokenizer_costs.native_pdf_cost`).
 *
 * **An Agent step** pays for its own copy of the card, the request and the ticked files, because
 * four Agents have four system prompts and share no cached prefix (§11). It is given the files by
 * reference and may open only part of them, so this is an upper bound for it.
 *
 * **A prompt step** (workflow-designer §21.3) gets no card, and the files only when it reads them.
 * **A checklist step** (§22.3) makes one call per field set, each also paying its own field list
 * and the constant checklist tool and frame (`callExtraTokens`).
 *
 * Every prompt or checklist call sends the documents first, then a cachePoint
 * (`inference_api/chat/workflow_prompt.py`). So on a model that takes one, the first call of a
 * kind on a model writes the documents to the cache at the cache-write rate, and every later call
 * of that kind on that model reads them at the cache-read rate. Prompt steps and checklist steps
 * on one model are two groups (the checklist's tool renders ahead of the documents), so the
 * documents are written once for each. The rates are the catalog row's: a read is 0.1x input on
 * most Claude models and 0.05x on Sonnet 5.5 and Opus 5.5.
 */

/**
 * Tokens a model bills per model-neutral token (`tokens.text`, characters / 4), from the token
 * profile's measured factors: `backend/src/apis/shared/files/tokenizer_costs.py`
 * (`LEGACY_TOKENIZER_FACTOR`, `DEFAULT_TOKENIZER_FACTOR`, `_LEGACY_TOKENIZER_MODELS`), measured on
 * dev 2026-11-10 and summarised in CLAUDE.md's attachment-plan paragraph. Keep the two in step.
 *
 * The factor applies to text only. A PDF's page images cost the same on every model.
 */
export const TOKENIZER_FACTORS = {
  /** Haiku 4.5 and Sonnet 4.6. */
  legacy: 0.95,
  /** Every other model, and any id not listed. */
  default: 1.4,
} as const;

/** Model ids (by substring) on the legacy tokenizer. */
const LEGACY_TOKENIZER_MODELS = ['claude-haiku-4-5', 'claude-sonnet-4-6'] as const;

export function tokenizerFactor(modelId: string | null | undefined): number {
  const id = (modelId ?? '').toLowerCase();
  return LEGACY_TOKENIZER_MODELS.some((key) => id.includes(key)) ? TOKENIZER_FACTORS.legacy : TOKENIZER_FACTORS.default;
}

/**
 * What a cache write and a cache read cost against the model's base input rate (Bedrock prompt
 * caching, 5-minute TTL), for a catalog row that names no cache rates of its own.
 */
export const CACHE_WRITE_FACTOR = 1.25;
export const CACHE_READ_FACTOR = 0.1;

/** The constant `record_checklist` tool and checklist frame ahead of the documents: ~850 tokens (D.7b). */
export const CHECKLIST_FRAME_TOKENS = 850;

/** One field's line in a checklist call's field list (name, title, type, what to find), roughly. */
export const CHECKLIST_FIELD_TOKENS = 40;

/**
 * One ticked document in the two parts a price needs (`GET /files`: `textTokens` and
 * `pageImageTokens`, from `document_estimate.facts_token_parts` on the server).
 */
export interface EstimateFile {
  /** Its text, characters / 4: billed at each model's tokenizer factor. */
  textTokens: number;
  /** A PDF's page images, the same on every model; 0 for any other format. */
  pageImageTokens: number;
}

/**
 * A listed file as the estimate prices it; `null` for one not yet prepared. A listing with no
 * parts (an app-api from before they were sent) gives its one `estimatedTokens`, all of it text.
 */
export function estimateFile(
  file: { textTokens?: number | null; pageImageTokens?: number | null; estimatedTokens?: number | null } | undefined,
): EstimateFile | null {
  if (!file) return null;
  if (typeof file.textTokens === 'number') return { textTokens: file.textTokens, pageImageTokens: file.pageImageTokens ?? 0 };
  return typeof file.estimatedTokens === 'number' ? { textTokens: file.estimatedTokens, pageImageTokens: 0 } : null;
}

/** What `modelId` bills for one document: its text at the model's tokenizer, plus a PDF's page images. */
export function documentTokens(file: EstimateFile, modelId: string | null | undefined): number {
  return Math.ceil(file.textTokens * tokenizerFactor(modelId)) + file.pageImageTokens;
}

/**
 * What a prompt step adds to its estimate: no card, the files only when it reads them, and its
 * model's group of prompt steps to share one cached copy of them with. `caches` is false for a
 * model that takes no cachePoint, where every call pays the documents in full.
 */
export function promptEstimate(
  modelId: string | null | undefined,
  readsFiles: boolean,
  caches = true,
): Pick<EstimateStep, 'card' | 'files' | 'cacheGroup'> {
  return { card: false, files: readsFiles, ...(caches ? { cacheGroup: `prompt:${modelId ?? ''}` } : {}) };
}

/** What a checklist step adds to its estimate: one call per field set, sharing its model's documents. */
export function checklistEstimate(
  modelId: string | null | undefined,
  fieldSets: readonly { fieldCount?: number }[] | undefined,
  caches = true,
): Pick<EstimateStep, 'card' | 'files' | 'callExtraTokens' | 'cacheGroup'> {
  const sets = fieldSets?.length ? fieldSets : [{}];
  return {
    card: false,
    files: true,
    callExtraTokens: sets.map((set) => CHECKLIST_FRAME_TOKENS + (set.fieldCount ?? 0) * CHECKLIST_FIELD_TOKENS),
    ...(caches ? { cacheGroup: `checklist:${modelId ?? ''}` } : {}),
  };
}

/** One step's inputs to the estimate. */
export interface EstimateStep {
  modelId: string | null;
  /** USD per million input tokens; `null` when the catalog gives none. */
  inputPricePerMillionTokens: number | null;
  /** The step's request, which goes in its first message. */
  request: string;
  /** The step is sent the card. False for a prompt step; absent means true. */
  card?: boolean;
  /** The step is sent the ticked files. False for a prompt step that doesn't read them; absent means true. */
  files?: boolean;
  /**
   * One entry per model call the step makes, each the tokens that call adds besides the request
   * and the files: a checklist step's field list and frame. Absent means one call adding nothing.
   */
  callExtraTokens?: readonly number[];
  /**
   * Calls sharing a group send one cached copy of the files: the group's first call pays them at
   * the cache-write rate and every later one at the cache-read rate. Absent: every call pays them
   * in full at the input rate (an Agent step, or a model that takes no cachePoint).
   */
  cacheGroup?: string;
  /** The model's catalog cache rates, USD per million tokens. Absent: the input rate times the factors above. */
  cacheWritePricePerMillionTokens?: number | null;
  cacheReadPricePerMillionTokens?: number | null;
}

export interface RunEstimateInput {
  steps: readonly EstimateStep[];
  /** The card as it will be sent ("" when removed). */
  card: string;
  /** Each ticked file (`estimateFile`); `null` for one not yet prepared. */
  files: readonly (EstimateFile | null | undefined)[];
}

function priced(rate: number | null | undefined): rate is number {
  return typeof rate === 'number' && Number.isFinite(rate) && rate > 0;
}

/** `null` when any step or file can't be priced: the sheet says "estimate unavailable". */
export function estimateRunInputUsd(input: RunEstimateInput): number | null {
  if (input.steps.length === 0) return null;
  const anyFiles = input.steps.some((step) => step.files !== false);
  const files = input.files.filter((file): file is EstimateFile => !!file);
  if (anyFiles && files.length !== input.files.length) return null;
  // The card and request are counted as the server counts its excerpt: four characters a token.
  const card = Math.ceil(input.card.length / 4);
  let total = 0;
  const warmed = new Set<string>();
  for (const step of input.steps) {
    const rate = step.inputPricePerMillionTokens;
    // A rate of 0 is the SPA's placeholder default model, not a free one.
    if (!priced(rate)) return null;
    const writeRate = priced(step.cacheWritePricePerMillionTokens) ? step.cacheWritePricePerMillionTokens : rate * CACHE_WRITE_FACTOR;
    const readRate = priced(step.cacheReadPricePerMillionTokens) ? step.cacheReadPricePerMillionTokens : rate * CACHE_READ_FACTOR;
    const documents = step.files === false ? 0 : files.reduce((sum, file) => sum + documentTokens(file, step.modelId), 0);
    const own = (step.card === false ? 0 : card) + Math.ceil(step.request.length / 4);
    // Only a call that sends the documents writes or reads the group's cached copy of them.
    const group = documents > 0 ? step.cacheGroup : undefined;
    for (const extra of step.callExtraTokens ?? [0]) {
      total += ((own + extra) * tokenizerFactor(step.modelId) * rate) / 1_000_000;
      const documentRate = group === undefined ? rate : warmed.has(group) ? readRate : writeRate;
      if (group !== undefined) warmed.add(group);
      total += (documents * documentRate) / 1_000_000;
    }
  }
  return total;
}

/** "About $0.90" / "Under $0.01": the estimate as the sheet words it. */
export function formatEstimateUsd(usd: number): string {
  if (usd < 0.01) return 'Under $0.01';
  return `About $${usd.toFixed(2)}`;
}

/** What follows the amount on the sheet: the estimate is input only, and says what that leaves out. */
export const ESTIMATE_SCOPE = 'for what the steps are sent (estimate). Their answers and any follow-up cost extra.';
