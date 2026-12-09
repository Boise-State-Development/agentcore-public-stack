import { describe, it, expect } from 'vitest';
import {
  BlueprintTools,
  actEntry,
  assistantsLabel,
  copyCount,
  emptyContent,
  listHolding,
  parseActEntry,
  publishPreviewText,
  refsCollide,
  resolveListSelection,
} from './blueprint.model';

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

describe('refsCollide', () => {
  it('collides on the same ref and on a whole server against any of its tools', () => {
    expect(refsCollide('gmail', 'gmail')).toBe(true);
    expect(refsCollide('gmail', 'gmail::send')).toBe(true);
    expect(refsCollide('gmail::send', 'gmail')).toBe(true);
    expect(refsCollide('gmail::send', 'gmail::send')).toBe(true);
  });

  it('lets two tools of one server, or two servers, sit apart', () => {
    expect(refsCollide('gmail::get_thread', 'gmail::send')).toBe(false);
    expect(refsCollide('gmail', 'calendar')).toBe(false);
  });
});

describe('listHolding', () => {
  const tools: BlueprintTools = { required: ['gmail::get_thread'], recommended: ['calendar'], forbidden: ['gmail::send'] };

  it('names the other list a ref would collide with', () => {
    expect(listHolding('gmail', tools, 'recommended')).toBe('required');
    expect(listHolding('gmail::send', tools, 'required')).toBe('forbidden');
    expect(listHolding('calendar::list', tools, 'forbidden')).toBe('recommended');
  });

  it('ignores the list being edited and refs that sit apart', () => {
    expect(listHolding('gmail::get_thread', tools, 'required')).toBeNull();
    expect(listHolding('gmail::create_draft', tools, 'recommended')).toBeNull();
  });
});

describe('resolveListSelection', () => {
  const serverTools = (id: string) => (id === 'gmail' ? ['get_thread', 'send', 'create_draft'] : []);

  it('keeps every ref the selector reported, in its order, the uncataloged ones included', () => {
    const tools: BlueprintTools = { required: ['zeta', 'old_tool', 'alpha'], recommended: [], forbidden: [] };
    expect(resolveListSelection(tools, 'required', ['zeta', 'old_tool', 'alpha', 'gmail'], serverTools)).toEqual([
      'zeta',
      'old_tool',
      'alpha',
      'gmail',
    ]);
  });

  it('adds a server another list holds tools of as its other tools', () => {
    const tools: BlueprintTools = { required: [], recommended: [], forbidden: ['gmail::send'] };
    expect(resolveListSelection(tools, 'required', ['gmail'], serverTools)).toEqual([
      'gmail::get_thread',
      'gmail::create_draft',
    ]);
  });

  it('adds nothing when every tool of the server is held elsewhere', () => {
    const tools: BlueprintTools = { required: [], recommended: [], forbidden: ['calendar::list'] };
    expect(resolveListSelection(tools, 'required', ['calendar'], serverTools)).toEqual([]);
  });

  it('keeps a whole server the list already held', () => {
    const tools: BlueprintTools = { required: ['gmail'], recommended: [], forbidden: ['gmail::send'] };
    expect(resolveListSelection(tools, 'required', ['gmail'], serverTools)).toEqual(['gmail']);
  });
});

describe('actEntry', () => {
  it('writes and reads {catalogId}/{toolName}', () => {
    expect(actEntry('gmail', 'create_draft')).toBe('gmail/create_draft');
    expect(parseActEntry('gmail/create_draft')).toEqual({ source: 'gmail', toolName: 'create_draft' });
  });
});
