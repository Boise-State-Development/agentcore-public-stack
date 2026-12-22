import { describe, expect, it } from 'vitest';
import {
  ESTIMATE_SCOPE,
  EstimateFile,
  EstimateStep,
  checklistEstimate,
  documentTokens,
  estimateFile,
  estimateRunInputUsd,
  formatEstimateUsd,
  promptEstimate,
} from './workflow-run-estimate';

/**
 * A saved workflow's run on dev on 2026-12-01: one 32-page native PDF, three prompt steps
 * on Sonnet 5.5 and two on Opus 5.5, and two checklist steps on Sonnet 5.5 with 8 and 7 field sets
 * (15 calls). The sheet said about $0.10, the run cost $2.13, and its 20 step calls' input side
 * (plain input, cache writes and cache reads on the `C#` rows, no output) came to $1.139:
 *
 *   prompt, Sonnet 5.5   one write of 79,754, two reads, 2,878 plain    $0.243
 *   prompt, Opus 5.5     one write of 79,754, one read, 9,696 plain     $0.499
 *   checklist, Sonnet    one write of 80,668, 14 reads, 23,313 plain    $0.397
 */
const MEASURED_INPUT_USD = 1.139;

const SONNET = 'us.anthropic.claude-sonnet-5-5';
const OPUS = 'us.anthropic.claude-opus-5-5';
/** Dev's catalog rows (USD per million tokens): a cache read is 0.05x input on both. */
const RATES = {
  [SONNET]: { inputPricePerMillionTokens: 2.2, cacheWritePricePerMillionTokens: 2.75, cacheReadPricePerMillionTokens: 0.11 },
  [OPUS]: { inputPricePerMillionTokens: 4.4, cacheWritePricePerMillionTokens: 5.5, cacheReadPricePerMillionTokens: 0.22 },
};

/** The PDF as `GET /files` now describes it: `tokens.text` 21,427 and 32 pages at 1,565. */
const PDF: EstimateFile = { textTokens: 21_427, pageImageTokens: 32 * 1_565 };
/** What the same listing's `estimatedTokens` said (text plus bytes / 4): 1.9x what was billed. */
const PDF_ESTIMATED_TOKENS = 148_667;

function prompt(modelId: keyof typeof RATES, requestChars: number): EstimateStep {
  return { modelId, ...RATES[modelId], request: 'r'.repeat(requestChars), ...promptEstimate(modelId, true) };
}

function checklist(modelId: keyof typeof RATES, requestChars: number, fieldCounts: number[]): EstimateStep {
  return {
    modelId,
    ...RATES[modelId],
    request: 'r'.repeat(requestChars),
    ...checklistEstimate(modelId, fieldCounts.map((fieldCount) => ({ fieldCount }))),
  };
}

/** The workflow's seven steps, with each instruction's length and each field set's field count. */
const RUN_STEPS: EstimateStep[] = [
  prompt(SONNET, 3451),
  prompt(OPUS, 2914),
  prompt(SONNET, 2408),
  prompt(SONNET, 3764),
  checklist(SONNET, 2219, [8, 10, 7, 6, 9, 13, 8, 4]),
  checklist(SONNET, 2210, [7, 6, 6, 8, 8, 7, 7]),
  prompt(OPUS, 4663),
];

describe('the run estimate for prompt and checklist steps over a native PDF', () => {
  it('prices the PDF as each model is billed for it: text at the tokenizer factor, plus page images', () => {
    // 80,078 here; the run's calls reported 79,754 and 80,668 with their system prompt and tools.
    expect(documentTokens(PDF, SONNET)).toBe(Math.ceil(21_427 * 1.4) + 50_080);
    // The page images are not scaled by the tokenizer factor.
    expect(documentTokens(PDF, 'us.anthropic.claude-haiku-4-5-20251001-v1:0')).toBe(Math.ceil(21_427 * 0.95) + 50_080);
  });

  it('lands within a factor of two of the measured input-side cost', () => {
    const usd = estimateRunInputUsd({ steps: RUN_STEPS, card: '', files: [PDF] })!;

    expect(usd).toBeGreaterThan(MEASURED_INPUT_USD / 2);
    expect(usd).toBeLessThan(MEASURED_INPUT_USD * 2);
    // One write per model and kind, reads after it, and 15 checklist calls: $0.245 + $0.470 + $0.422.
    expect(usd).toBeCloseTo(1.1374, 3);
    expect(`${formatEstimateUsd(usd)} ${ESTIMATE_SCOPE}`).toBe(
      'About $1.14 for what the steps are sent (estimate). Their answers and any follow-up cost extra.',
    );
  });

  it('is what the sheet showed before: about $0.10 with no file counted', () => {
    // The steps' own instructions and the checklist frames alone: the figure a sheet with no file
    // ticked showed, a twelfth of the input bill. The sheet no longer shows a figure in that state.
    const usd = estimateRunInputUsd({ steps: RUN_STEPS, card: '', files: [] })!;
    expect(usd).toBeCloseTo(0.098, 3);
    expect(usd).toBeLessThan(MEASURED_INPUT_USD / 10);
  });

  it('writes the documents once per model and per kind, and reads them on every later call', () => {
    const one = (steps: EstimateStep[]) => estimateRunInputUsd({ steps, card: '', files: [PDF] })!;
    const doc = documentTokens(PDF, SONNET);
    const write = (doc * 2.75) / 1_000_000;
    const read = (doc * 0.11) / 1_000_000;
    const bare = { ...prompt(SONNET, 0) };

    expect(one([bare])).toBeCloseTo(write, 10);
    expect(one([bare, bare, bare])).toBeCloseTo(write + 2 * read, 10);
    // Another model is another cache.
    expect(one([bare, prompt(OPUS, 0)])).toBeCloseTo(write + (documentTokens(PDF, OPUS) * 5.5) / 1_000_000, 10);
    // Prompt steps and checklist steps on one model are two groups: the documents are written twice.
    const sets = checklist(SONNET, 0, [0, 0, 0]);
    const frames = (3 * 850 * 1.4 * 2.2) / 1_000_000;
    expect(one([bare, sets])).toBeCloseTo(2 * write + 2 * read + frames, 10);
  });

  it('uses the input rate times 1.25 and 0.1 for a row that names no cache rates', () => {
    const step: EstimateStep = { modelId: SONNET, inputPricePerMillionTokens: 3, request: '', ...promptEstimate(SONNET, true) };
    const doc = documentTokens(PDF, SONNET);
    const usd = estimateRunInputUsd({ steps: [step, step], card: '', files: [PDF] })!;
    expect(usd).toBeCloseTo((doc * 3 * 1.25 + doc * 3 * 0.1) / 1_000_000, 10);
  });

  it('charges every call the documents in full on a model that takes no cachePoint', () => {
    const nova = 'us.amazon.nova-pro-v1:0';
    const step: EstimateStep = {
      modelId: nova,
      inputPricePerMillionTokens: 0.8,
      request: '',
      ...checklistEstimate(nova, [{ fieldCount: 0 }, { fieldCount: 0 }], false),
    };
    const usd = estimateRunInputUsd({ steps: [step], card: '', files: [PDF] })!;
    expect(usd).toBeCloseTo((2 * (documentTokens(PDF, nova) + 850 * 1.4) * 0.8) / 1_000_000, 10);
  });

  it('a prompt step that reads no files neither writes nor reads the cached documents', () => {
    const reader = prompt(SONNET, 0);
    const summary: EstimateStep = { modelId: SONNET, ...RATES[SONNET], request: '', ...promptEstimate(SONNET, false) };
    const usd = estimateRunInputUsd({ steps: [summary, reader], card: '', files: [PDF] })!;
    // The reader still pays the write, though a step on its model came first.
    expect(usd).toBeCloseTo((documentTokens(PDF, SONNET) * 2.75) / 1_000_000, 10);
  });
});

describe('the run estimate for a text-only file', () => {
  it('does not move for Agent steps: card, request and file text at each model’s rate and tokenizer', () => {
    const steps: EstimateStep[] = [
      { modelId: 'claude-sonnet-4-6', inputPricePerMillionTokens: 3, request: '' },
      { modelId: 'claude-opus-5-5', inputPricePerMillionTokens: 5, request: '' },
    ];
    const usd = estimateRunInputUsd({
      steps,
      card: 'x'.repeat(4000), // 1,000 tokens
      files: [{ textTokens: 99_000, pageImageTokens: 0 }],
    })!;
    // 100k tokens: 0.95 × 100k × $3/M + 1.40 × 100k × $5/M, as before this change.
    expect(usd).toBeCloseTo(0.285 + 0.7, 6);
    expect(formatEstimateUsd(usd)).toBe('About $0.98');
  });

  it('a small run stays small: one prompt step over a 2,000-token text file', () => {
    const step: EstimateStep = { modelId: SONNET, ...RATES[SONNET], request: 'r'.repeat(400), ...promptEstimate(SONNET, true) };
    const usd = estimateRunInputUsd({ steps: [step], card: '', files: [{ textTokens: 2_000, pageImageTokens: 0 }] })!;
    // 2,800 tokens written to the cache at $2.75/M and a 100-token request: under a cent, as before.
    expect(usd).toBeCloseTo((2_800 * 2.75 + 140 * 2.2) / 1_000_000, 10);
    expect(formatEstimateUsd(usd)).toBe('Under $0.01');
  });
});

describe('a listed file as the estimate prices it', () => {
  it('takes the two parts when the listing has them', () => {
    expect(estimateFile({ textTokens: 21_427, pageImageTokens: 50_080, estimatedTokens: PDF_ESTIMATED_TOKENS })).toEqual(PDF);
    expect(estimateFile({ textTokens: 4_000, pageImageTokens: null, estimatedTokens: 4_000 })).toEqual({
      textTokens: 4_000,
      pageImageTokens: 0,
    });
  });

  it('falls back to the one count from a listing without them, and is null for an unprepared file', () => {
    expect(estimateFile({ estimatedTokens: 99_000 })).toEqual({ textTokens: 99_000, pageImageTokens: 0 });
    expect(estimateFile({ estimatedTokens: null })).toBeNull();
    expect(estimateFile(undefined)).toBeNull();
  });
});
