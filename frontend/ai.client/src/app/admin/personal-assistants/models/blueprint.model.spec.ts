import { describe, it, expect } from 'vitest';
import { assistantsLabel, copyCount, emptyContent, publishPreviewText } from './blueprint.model';

describe('copyCount', () => {
  it('adds every version and reads a missing map as none', () => {
    const base = {
      blueprintId: 'bp-aaaaaaaaaaaa',
      name: 'Assistant',
      emoji: '',
      status: 'published' as const,
      latestVersion: 2,
      roles: [],
      draft: emptyContent(),
      createdAt: '',
      updatedAt: '',
    };
    expect(copyCount({ ...base, copies: { '1': 2, '2': 3 } })).toBe(5);
    expect(copyCount(base)).toBe(0);
  });
});

describe('assistantsLabel', () => {
  it('says one assistant in the singular', () => {
    expect(assistantsLabel(1)).toBe('1 assistant');
    expect(assistantsLabel(0)).toBe('0 assistants');
  });
});

describe('publishPreviewText', () => {
  it('says nothing when no assistant would adopt the version', () => {
    expect(publishPreviewText(null)).toBeNull();
    expect(publishPreviewText({ copies: 0, instructionTokens: 900 })).toBeNull();
  });

  it('prices the one cache rewrite each copy pays', () => {
    expect(publishPreviewText({ copies: 40, instructionTokens: 1000, estimatedUsd: 0.15 })).toBe(
      '40 assistants will each rewrite their cached prompt once, about $0.15.',
    );
    expect(publishPreviewText({ copies: 1, instructionTokens: 1000, estimatedUsd: 0.004 })).toBe(
      '1 assistant will rewrite its cached prompt once, under $0.01.',
    );
  });

  it('still counts copies when the model has no price', () => {
    expect(publishPreviewText({ copies: 3, instructionTokens: 1000, estimatedUsd: null })).toBe(
      '3 assistants will each rewrite their cached prompt once.',
    );
  });
});
