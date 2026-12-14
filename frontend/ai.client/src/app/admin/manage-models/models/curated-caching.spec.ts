import { describe, it, expect } from 'vitest';
import { CURATED_MODELS_BY_PROVIDER, CuratedModel } from './curated-models';
import { CACHING_FORCED_PROVIDERS, ModelProvider } from './managed-model.model';

/**
 * Every curated model carries a complete caching decision (issue #642).
 *
 * The failure this guards is silent: a model that caches but has no cache-read
 * rate prices every cached token at $0.00 while the provider bills it, and on a
 * warm conversation most input tokens are cached. That has happened twice
 * (Mantle GPT-5.4, #963; direct OpenAI and Gemini, #642). The checklist for
 * adding a model is `.kiro/steering/model-caching.md`.
 */
const rows: [ModelProvider, CuratedModel][] = (
  Object.entries(CURATED_MODELS_BY_PROVIDER) as [ModelProvider, CuratedModel[]][]
).flatMap(([provider, models]) => models.map(m => [provider, m] as [ModelProvider, CuratedModel]));

const label = ([provider, m]: [ModelProvider, CuratedModel]) => `${provider}/${m.key}`;

describe('curated caching decisions', () => {
  it('has curated models to check', () => {
    expect(rows.length).toBeGreaterThan(0);
  });

  it.each(rows.map(r => [label(r), r] as const))('%s is filed under its own provider', (_, [provider, m]) => {
    expect(m.template.provider).toBe(provider);
  });

  it.each(rows.map(r => [label(r), r] as const))('%s sets supportsCaching explicitly', (_, [, m]) => {
    expect(typeof m.template.supportsCaching).toBe('boolean');
  });

  it.each(rows.filter(([p]) => CACHING_FORCED_PROVIDERS.includes(p)).map(r => [label(r), r] as const))(
    '%s caches, because its provider always does',
    (_, [, m]) => {
      expect(m.template.supportsCaching).toBe(true);
    },
  );

  it.each(rows.filter(([, m]) => m.template.supportsCaching).map(r => [label(r), r] as const))(
    '%s has both cache rates, and reads at no more than the input rate',
    (_, [, m]) => {
      const { cacheReadPricePerMillionTokens: read, cacheWritePricePerMillionTokens: write } = m.template;
      // A write rate of 0 is a real value (no write SKU), not a missing one.
      expect(typeof read).toBe('number');
      expect(typeof write).toBe('number');
      expect(read).toBeGreaterThanOrEqual(0);
      expect(write).toBeGreaterThanOrEqual(0);
      expect(read).toBeLessThanOrEqual(m.template.inputPricePerMillionTokens);
    },
  );

  it.each(rows.filter(([, m]) => !m.template.supportsCaching).map(r => [label(r), r] as const))(
    '%s carries no cache rates while caching is off',
    (_, [, m]) => {
      expect(m.template.cacheReadPricePerMillionTokens ?? null).toBeNull();
      expect(m.template.cacheWritePricePerMillionTokens ?? null).toBeNull();
    },
  );
});
