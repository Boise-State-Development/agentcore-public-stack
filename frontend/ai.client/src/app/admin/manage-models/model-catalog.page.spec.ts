import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { Router, provideRouter } from '@angular/router';
import { Dialog } from '@angular/cdk/dialog';
import { Subject } from 'rxjs';
import { ModelCatalogPage } from './model-catalog.page';
import { ManagedModelsService } from './services/managed-models.service';
import { CuratedModelPrefillService } from './services/curated-model-prefill.service';
import { AddCuratedModelDialogComponent } from './components/add-curated-model-dialog.component';
import {
  CURATED_BEDROCK_MODELS,
  CURATED_BEDROCK_RESPONSES_MODELS,
  CURATED_MANTLE_MODELS,
} from './models/curated-models';
import { requiresProviderReview } from './models/managed-model.model';

function createMockManagedModelsService(overrides: Partial<{
  isModelAdded: (modelId: string) => boolean;
  createModel: ReturnType<typeof vi.fn>;
}> = {}) {
  return {
    isModelAdded: overrides.isModelAdded ?? (() => false),
    createModel: overrides.createModel ?? vi.fn().mockResolvedValue({ id: 'created' }),
  };
}

function createMockPrefillService() {
  return {
    set: vi.fn(),
    consume: vi.fn().mockReturnValue(null),
  };
}

/**
 * Mock CDK Dialog: each call to `open()` returns a dialogRef whose `closed`
 * observable can be resolved imperatively in the test via the returned
 * `resolve()` helper.
 */
function createMockDialog() {
  const opened: Array<{ component: unknown; data: unknown; closed: Subject<unknown> }> = [];
  const open = vi.fn((component: unknown, config: { data: unknown }) => {
    const closed = new Subject<unknown>();
    opened.push({ component, data: config.data, closed });
    return { closed };
  });
  const lastOpened = () => opened[opened.length - 1];
  const resolveLast = (value: unknown) => {
    const last = lastOpened();
    last.closed.next(value);
    last.closed.complete();
  };
  return { open, opened, lastOpened, resolveLast };
}

describe('ModelCatalogPage', () => {
  let mockService: ReturnType<typeof createMockManagedModelsService>;
  let mockPrefill: ReturnType<typeof createMockPrefillService>;
  let mockDialog: ReturnType<typeof createMockDialog>;
  let routerNavigate: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    mockService = createMockManagedModelsService();
    mockPrefill = createMockPrefillService();
    mockDialog = createMockDialog();
    routerNavigate = vi.fn().mockResolvedValue(true);

    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: ManagedModelsService, useValue: mockService },
        { provide: CuratedModelPrefillService, useValue: mockPrefill },
        { provide: Dialog, useValue: mockDialog },
      ],
    });
    TestBed.overrideComponent(ModelCatalogPage, {
      set: { template: '<div></div>' },
    });
    TestBed.overrideProvider(Router, { useValue: { navigate: routerNavigate } });
  });

  afterEach(() => {
    TestBed.resetTestingModule();
  });

  function createComponent() {
    const fixture = TestBed.createComponent(ModelCatalogPage);
    fixture.detectChanges();
    return fixture.componentInstance;
  }

  it('defaults to the Bedrock tab and renders the curated entries', () => {
    const page = createComponent();
    expect(page.activeTab()).toBe('bedrock');
    expect(page.visibleModels().map(m => m.key)).toEqual(
      CURATED_BEDROCK_MODELS.map(m => m.key),
    );
  });

  it('shows an empty list when switching to OpenAI or Gemini (Coming soon state)', () => {
    const page = createComponent();
    page.selectTab('openai');
    expect(page.visibleModels()).toEqual([]);
    page.selectTab('gemini');
    expect(page.visibleModels()).toEqual([]);
  });

  it('Preview & customize hands the template to the prefill service and navigates to the form', () => {
    const page = createComponent();
    const target = CURATED_BEDROCK_MODELS[0];

    page.previewCuratedModel(target);

    expect(mockPrefill.set).toHaveBeenCalledWith(target.template);
    expect(routerNavigate).toHaveBeenCalledWith(['/admin/manage-models/new']);
    expect(mockService.createModel).not.toHaveBeenCalled();
  });

  it('addCuratedModel opens the role-picker dialog with the model in data', () => {
    const page = createComponent();
    const target = CURATED_BEDROCK_MODELS[0];

    page.addCuratedModel(target);

    expect(mockDialog.open).toHaveBeenCalledTimes(1);
    expect(mockDialog.opened[0].component).toBe(AddCuratedModelDialogComponent);
    expect(mockDialog.opened[0].data).toEqual({ model: target });
  });

  it('POSTs the template with selected roles when the dialog resolves with role IDs', async () => {
    const page = createComponent();
    const target = CURATED_BEDROCK_MODELS[0];

    const pending = page.addCuratedModel(target);
    mockDialog.resolveLast(['role-user', 'role-admin']);
    await pending;

    expect(mockService.createModel).toHaveBeenCalledWith({
      ...target.template,
      allowedAppRoles: ['role-user', 'role-admin'],
    });
    expect(routerNavigate).toHaveBeenCalledWith(['/admin/manage-models']);
    expect(page.addingKey()).toBeNull();
  });

  it('does not POST when the dialog is cancelled', async () => {
    const page = createComponent();
    const target = CURATED_BEDROCK_MODELS[0];

    const pending = page.addCuratedModel(target);
    mockDialog.resolveLast(undefined);
    await pending;

    expect(mockService.createModel).not.toHaveBeenCalled();
    expect(routerNavigate).not.toHaveBeenCalled();
  });

  it('marks a model as already added when the service reports it exists', () => {
    const existingId = CURATED_BEDROCK_MODELS[0].template.modelId;
    mockService = createMockManagedModelsService({
      isModelAdded: (id) => id === existingId,
    });
    TestBed.overrideProvider(ManagedModelsService, { useValue: mockService });

    const page = createComponent();
    expect(page.isAlreadyAdded(existingId)).toBe(true);
    expect(page.isAlreadyAdded(CURATED_BEDROCK_MODELS[1].template.modelId)).toBe(false);
  });

  it('does not open the dialog when the model is already in the managed list', () => {
    const target = CURATED_BEDROCK_MODELS[0];
    mockService = createMockManagedModelsService({
      isModelAdded: (id) => id === target.template.modelId,
    });
    TestBed.overrideProvider(ManagedModelsService, { useValue: mockService });

    const page = createComponent();
    page.addCuratedModel(target);
    expect(mockDialog.open).not.toHaveBeenCalled();
  });

  it('surfaces backend error.detail inline on the card without navigating', async () => {
    const failure = Object.assign(new Error('http failed'), {
      error: { detail: 'Model ID already in use' },
    });
    mockService = createMockManagedModelsService({
      createModel: vi.fn().mockRejectedValue(failure),
    });
    TestBed.overrideProvider(ManagedModelsService, { useValue: mockService });

    const page = createComponent();
    const target = CURATED_BEDROCK_MODELS[0];

    const pending = page.addCuratedModel(target);
    mockDialog.resolveLast(['role-user']);
    await pending;

    expect(page.errorFor(target.key)).toBe('Model ID already in use');
    expect(routerNavigate).not.toHaveBeenCalled();
    expect(page.addingKey()).toBeNull();
  });

  it('renders curated Mantle cards (with vetted API surface) on the Mantle tab', () => {
    const page = createComponent();
    page.selectTab('mantle');

    const keys = page.visibleModels().map(m => m.key);
    expect(keys).toEqual(CURATED_MANTLE_MODELS.map(m => m.key));

    // The Qwen coder speaks Chat Completions.
    const qwen = page.visibleModels().find(m => m.key === 'qwen3-coder-30b');
    expect(qwen?.template.apiMode).toBe('chat');
    // Open-weight Qwen does not cache.
    expect(qwen?.template.supportsCaching).toBe(false);
  });

  it.each([
    ['grok-4-6', 0.55],
    ['grok-4-3', 0.2],
  ])('prices %s cache reads at its own rate with no write fee', (key, cacheRead) => {
    // Grok caches implicitly on Mantle with a read SKU and no write SKU, at a
    // read ratio that is NOT the 0.1x default (issue #642).
    const grok = CURATED_MANTLE_MODELS.find(m => m.key === key);
    expect(grok?.template.supportsCaching).toBe(true);
    expect(grok?.template.cacheReadPricePerMillionTokens).toBe(cacheRead);
    expect(grok?.template.cacheWritePricePerMillionTokens).toBe(0);
    expect(grok?.template.apiMode).toBe('responses');
  });

  it('keeps Gemma 4 off caching, with no cache rates', () => {
    // Its card claims implicit caching, but there is no cache-read SKU and a
    // live probe read 0 cached tokens on a repeated prompt (issue #642).
    const gemma = CURATED_MANTLE_MODELS.find(m => m.key === 'gemma-4-31b');
    expect(gemma?.template.supportsCaching).toBe(false);
    expect(gemma?.template.cacheReadPricePerMillionTokens).toBeUndefined();
    expect(gemma?.template.modelId.startsWith('google.gemma-4-')).toBe(true);
  });

  it('ignores a second addCuratedModel while a create is in flight', async () => {
    let resolveCreate: (value: unknown) => void = () => {};
    const createPromise = new Promise(res => { resolveCreate = res; });
    mockService = createMockManagedModelsService({
      createModel: vi.fn().mockReturnValue(createPromise),
    });
    TestBed.overrideProvider(ManagedModelsService, { useValue: mockService });

    const page = createComponent();
    const [first, second] = CURATED_BEDROCK_MODELS;

    const inFlight = page.addCuratedModel(first);
    mockDialog.resolveLast(['role-user']);
    // Wait for the dialog promise + into the createModel call before issuing the second.
    await Promise.resolve();
    await Promise.resolve();

    page.addCuratedModel(second);
    expect(mockDialog.open).toHaveBeenCalledTimes(1);

    resolveCreate({ id: 'created' });
    await inFlight;
    expect(page.addingKey()).toBeNull();
  });

  // These guard a mismatch that shipped and stayed live for months: every
  // curated Claude template declared the `global.*` rates while its `modelId`
  // named a `us.*` (Regional/CRIS) inference profile, which prices ~10% higher.
  // Nothing failed — the numbers were merely wrong, everywhere downstream.
  describe('curated Bedrock pricing', () => {
    // The CRIS tier a model id resolves to drives its rate card, so the two
    // must agree on every list that declares a tier — not just Bedrock's.
    const tieredModels = [...CURATED_BEDROCK_MODELS, ...CURATED_BEDROCK_RESPONSES_MODELS];

    it('declares a pricingTier that matches the tier its modelId names', () => {
      for (const model of tieredModels) {
        const expected = model.template.modelId.startsWith('global.') ? 'global' : 'regional';
        expect(`${model.key}:${model.pricingTier}`).toBe(`${model.key}:${expected}`);
      }
    });

    it('derives cache rates from base input at Bedrock\'s published multipliers', () => {
      // Published exceptions to the 1.25x write / 0.1x read default, each from
      // a source outside this file. Anything else that drifts is a typo.
      //  - Claude Opus 5.5 reads at 0.05x: Price List API, $0.22 against $4.40
      //    Regional ($0.20 against $4.00 Global), 2026-09-25.
      //  - Claude Sonnet 5.5 reads at 0.05x: Price List API, $0.11 against
      //    $2.20 Regional ($0.10 against $2.00 Global), 2026-11-13. Sonnet 5
      //    still reads at 0.1x.
      //  - Claude Opus 5.6 and Sonnet 5.6 keep the 5.5 rates, 0.05x reads
      //    included: Price List API, 2026-12-22.
      //  - Claude Fable 5.2 reads at 0.025x: Price List API, $0.20 against
      //    $8.00 Global ($0.22 against $8.80 Regional), 2026-11-14, matching
      //    Anthropic's first-party $0.20 cache read.
      //  - GPT-6.1 Sol reads at 0.05x: its card states the multiplier and
      //    publishes $0.11 against $2.20 US CRIS ($0.10 against $2.00 Global).
      //  - Kimi K3.1 reads at 0.05x: its card publishes $0.22 against $4.40
      //    US CRIS ($0.20 against $4.00 Global). K3 still reads at 0.1x.
      //  - Ergo 1.0 reads at 0.03x: Price List API, $0.033 against $1.10 US
      //    CRIS, 2026-12-02, and its card's Global $0.03 against $1.00.
      //  - GPT-5.5 has no write bucket: its card's cache-write cell is an em
      //    dash, and a live probe reported `cache_write_tokens: 0` on every turn
      //    while reading the prefix back from cache.
      const WRITE_MULTIPLIER: Record<string, number> = { 'gpt-5-5': 0 };
      const READ_MULTIPLIER: Record<string, number> = {
        'claude-opus-5-5': 0.05,
        'claude-opus-5-6': 0.05,
        'claude-sonnet-5-5': 0.05,
        'claude-sonnet-5-6': 0.05,
        'ergo-1-0': 0.03,
        'claude-fable-5-2': 0.025,
        'gpt-6-1-sol': 0.05,
        'kimi-k3-1': 0.05,
      };
      for (const model of tieredModels) {
        const t = model.template;
        if (!t.supportsCaching) continue;
        const input = t.inputPricePerMillionTokens;
        expect(t.cacheWritePricePerMillionTokens, model.key).toBeCloseTo(
          input * (WRITE_MULTIPLIER[model.key] ?? 1.25),
          6,
        );
        expect(t.cacheReadPricePerMillionTokens, model.key).toBeCloseTo(
          input * (READ_MULTIPLIER[model.key] ?? 0.1),
          6,
        );
      }
    });
  });

  describe('curated Claude Sonnet 5.5', () => {
    const sonnet = CURATED_BEDROCK_MODELS.find(m => m.key === 'claude-sonnet-5-5')!;

    it('uses the us. id dev can call, at Regional rates', () => {
      // Dev's SCP denies `global.*`; prod overrides to the Global id.
      expect(sonnet.template.modelId).toBe('us.anthropic.claude-sonnet-5-5');
      expect(sonnet.pricingTier).toBe('regional');
      expect(sonnet.template.inputPricePerMillionTokens).toBeCloseTo(2.2, 6);
      expect(sonnet.template.outputPricePerMillionTokens).toBeCloseTo(11.0, 6);
      expect(sonnet.template.cacheReadPricePerMillionTokens).toBeCloseTo(0.11, 6);
    });

    it('declares only effort and max_tokens; the backend owns thinking', () => {
      expect(Object.keys(sonnet.template.supportedParams?.params ?? {}).sort()).toEqual([
        'effort',
        'max_tokens',
      ]);
    });
  });

  describe('curated Claude Opus 5.6 and Sonnet 5.6', () => {
    const find = (key: string) => CURATED_BEDROCK_MODELS.find(m => m.key === key)!;

    it('adds Opus 5.6 disabled and marked for review, because it is a covered model', () => {
      const opus = find('claude-opus-5-6').template;
      expect(opus.modelId).toBe('us.anthropic.claude-opus-5-6');
      expect(opus.enabled).toBe(false);
      expect(opus.dataHandling).toBe('provider_review');
      expect(requiresProviderReview(opus.modelId)).toBe(true);
    });

    it('leaves Sonnet 5.6 a standard model', () => {
      const sonnet = find('claude-sonnet-5-6').template;
      expect(sonnet.modelId).toBe('us.anthropic.claude-sonnet-5-6');
      expect(sonnet.dataHandling ?? 'standard').toBe('standard');
      expect(requiresProviderReview(sonnet.modelId)).toBe(false);
    });

    it('declares only effort and max_tokens; the backend owns thinking', () => {
      for (const key of ['claude-opus-5-6', 'claude-sonnet-5-6']) {
        expect(Object.keys(find(key).template.supportedParams?.params ?? {}).sort()).toEqual([
          'effort',
          'max_tokens',
        ]);
      }
    });

    it('draws the covered line for Opus at 5.6, and reads no date stamp as a version', () => {
      expect(requiresProviderReview('us.anthropic.claude-opus-5-5')).toBe(false);
      expect(requiresProviderReview('anthropic.claude-opus-4-20250514-v1:0')).toBe(false);
      expect(requiresProviderReview('anthropic.claude-opus-5-20260701')).toBe(false);
      expect(requiresProviderReview('anthropic.claude-opus-6')).toBe(true);
      expect(requiresProviderReview('anthropic.claude-fable-5')).toBe(true);
    });
  });

  describe('curated Claude Fable 5.2', () => {
    const fable = CURATED_BEDROCK_MODELS.find(m => m.key === 'claude-fable-5-2')!;

    it('names the Global id at Global rates, 0.025x cache read', () => {
      expect(fable.template.modelId).toBe('global.anthropic.claude-fable-5-2');
      expect(fable.pricingTier).toBe('global');
      expect(fable.template.inputPricePerMillionTokens).toBeCloseTo(8.0, 6);
      expect(fable.template.outputPricePerMillionTokens).toBeCloseTo(40.0, 6);
      expect(fable.template.cacheWritePricePerMillionTokens).toBeCloseTo(10.0, 6);
      expect(fable.template.cacheReadPricePerMillionTokens).toBeCloseTo(0.2, 6);
    });

    it('declares the 1M window, not the inherited 200K', () => {
      expect(fable.template.maxInputTokens).toBe(1_000_000);
      expect(fable.template.maxOutputTokens).toBe(128_000);
    });

    it('is marked as kept for provider review, so its card says so before the add', () => {
      expect(fable.template.dataHandling).toBe('provider_review');
    });

    it('is added disabled, because the account must opt in to aws_review first', () => {
      // A covered model: under any other data-retention mode every request
      // 400s before inference. Enabling it is a governance decision (#1845).
      expect(fable.template.enabled).toBe(false);
      expect(fable.template.isDefault).toBe(false);
    });

    it('declares only effort and max_tokens; the backend owns thinking', () => {
      expect(Object.keys(fable.template.supportedParams?.params ?? {}).sort()).toEqual([
        'effort',
        'max_tokens',
      ]);
      expect(fable.template.supportedParams?.params?.['effort']?.default).toBe('high');
    });
  });

  describe('curated Claude Haiku 5.5', () => {
    const haiku = CURATED_BEDROCK_MODELS.find(m => m.key === 'claude-haiku-5-5')!;

    it('caps the window below the 100K long-context price step', () => {
      // The card's window is 1M, but a prompt over 100K bills 5x on every
      // bucket and the row holds one flat rate. Compaction forces a cut at
      // 0.7x this value, so anything over ~142K lets a turn cross the step.
      expect(haiku.template.maxInputTokens).toBe(100_000);
    });

    it('declares only the params the model accepts', () => {
      // Probed 2026-11-03: temperature and top_p 400 as deprecated, and the
      // backend owns thinking (adaptive + drop_block binding on every request).
      expect(Object.keys(haiku.template.supportedParams?.params ?? {}).sort()).toEqual([
        'effort',
        'max_tokens',
      ]);
    });

    it('is not the default model', () => {
      // Output tokens per turn are measured before it replaces Haiku 4.5.
      expect(haiku.template.isDefault).toBe(false);
    });
  });

  describe('curated bedrock-responses entries', () => {
    // The tab is a TRANSPORT, not a vendor. Three of its invariants below were
    // written when every entry was an `openai.*` id and are measured facts
    // about GPT-5.6 specifically — the 272K price boundary and the probed
    // parameter spec. Kimi K3 shares the transport and none of those facts, so
    // they are scoped here rather than silently widened to a model they were
    // never measured against.
    const OPENAI_FAMILY = CURATED_BEDROCK_RESPONSES_MODELS.filter(m =>
      m.template.modelId.includes('.openai.'),
    );
    const NON_OPENAI = CURATED_BEDROCK_RESPONSES_MODELS.filter(
      m => !m.template.modelId.includes('.openai.'),
    );

    it('keeps both families on the tab', () => {
      expect(OPENAI_FAMILY.length).toBeGreaterThan(0);
      expect(NON_OPENAI.map(m => m.key)).toEqual(['kimi-k3-1', 'kimi-k3']);
    });

    it('renders them on their own tab', () => {
      const page = createComponent();
      page.selectTab('bedrock-responses');

      expect(page.visibleModels().map(m => m.key)).toEqual(
        CURATED_BEDROCK_RESPONSES_MODELS.map(m => m.key),
      );
      expect(CURATED_BEDROCK_RESPONSES_MODELS.length).toBeGreaterThan(0);
    });

    it('never ships supportsCaching false — the provider forces it true', () => {
      // `false` here is not a preference but a false statement: these models
      // cache implicitly server-side and it cannot be turned off. Its only
      // effect would be to clear the cache rates, pricing cached tokens at
      // $0.00 while AWS bills them in full.
      for (const model of CURATED_BEDROCK_RESPONSES_MODELS) {
        expect(`${model.key}:${model.template.supportsCaching}`).toBe(`${model.key}:true`);
      }
    });

    it('pins the OpenAI family to the 272K short-context boundary', () => {
      // Load-bearing pricing, not just a cap: above 272K these models bill
      // input at 2x and output at 1.5x, and a CuratedModel holds one flat rate
      // per bucket. Raising this silently opens the second price card.
      for (const model of OPENAI_FAMILY) {
        expect(`${model.key}:${model.template.maxInputTokens}`).toBe(`${model.key}:272000`);
      }
    });

    it('lets Kimi K3 use its whole 1M window, because it has one price card', () => {
      // The 272K pin exists to keep ONE flat rate per bucket true where AWS
      // publishes TWO cards. Kimi K3's card publishes a single table per
      // inference option, so there is no second card to fall into and the cap
      // would only force early compaction at no saving. If Moonshot ever adds
      // a long-context card, this is the test that has to change first.
      const kimi = CURATED_BEDROCK_RESPONSES_MODELS.find(m => m.key === 'kimi-k3');

      expect(kimi?.template.maxInputTokens).toBe(1_000_000);
      expect(kimi?.template.providerName).toBe('Moonshot AI');
      // US CRIS column: $3.30 / $16.50. Global is cheaper ($3.00 / $15.00) and
      // is deliberately NOT used: dev sits under Control Tower SCP p-r61tynkc,
      // which denies bedrock:InvokeModel on every `global.*` profile (verified
      // against two Claude ids as well as this one). Curating the Global id
      // would put a model in the picker that 401s on first use.
      expect(kimi?.template.modelId).toBe('us.moonshotai.kimi-k3');
      expect(kimi?.template.inputPricePerMillionTokens).toBeCloseTo(3.3, 6);
      expect(kimi?.template.outputPricePerMillionTokens).toBeCloseTo(16.5, 6);
    });

    it('routes over the Responses API, which is the only surface that caches', () => {
      for (const model of CURATED_BEDROCK_RESPONSES_MODELS) {
        expect(`${model.key}:${model.template.apiMode}`).toBe(`${model.key}:responses`);
        expect(`${model.key}:${model.template.provider}`).toBe(`${model.key}:bedrock-responses`);
      }
    });

    it('declares only the MEASURED supportedParams, never a guessed one', () => {
      // Supersedes an earlier invariant that required NO spec at all. The bar
      // was never "no spec" — it was "no invented spec": a declared spec flips
      // the #915 guard from permissive to restrictive, so a guess silently
      // blocks params the model really accepts. AWS still publishes no
      // parameter table, so this spec comes from probing all four ids in
      // us-west-2 on 2026-09-12 (see the block comment on the array).
      //
      // If a future sibling is added without re-probing, this fails — which is
      // the point.
      for (const model of OPENAI_FAMILY) {
        const params = model.template.supportedParams?.params;
        expect(params, `${model.key} must declare a measured spec`).toBeTruthy();

        // The endpoint's own 400 enumerates exactly these, identically on all
        // four originals. GPT-6.1 Sol is the first to drop `none`: probed
        // 2026-10-09, it 400s with "'none' is not supported with the
        // 'us.openai.gpt-6.1-sol' model".
        const expectedLevels =
          model.key === 'gpt-6-1-sol'
            ? 'low,medium,high,xhigh,max'
            : 'none,low,medium,high,xhigh,max';
        expect(`${model.key}:${params!['reasoning_effort'].allowed?.join(',')}`).toBe(
          `${model.key}:${expectedLevels}`,
        );

        // Measured 400: "Unsupported parameter: 'temperature' is not supported
        // with this model." Declared false so the request never carries them.
        expect(`${model.key}:${params!['temperature'].supported}`).toBe(`${model.key}:false`);
        expect(`${model.key}:${params!['top_p'].supported}`).toBe(`${model.key}:false`);

        expect(`${model.key}:${params!['max_tokens'].supported}`).toBe(`${model.key}:true`);

        // `medium` pins what the provider was already doing implicitly —
        // measured at ~376 reasoning tokens unset vs ~308 for medium, so this
        // is cost-neutral-to-cheaper rather than an increase. A default must
        // stay a member of `allowed` or the backend drops it.
        expect(`${model.key}:${params!['reasoning_effort'].default}`).toBe(
          `${model.key}:medium`,
        );
        expect(params!['reasoning_effort'].allowed).toContain(
          params!['reasoning_effort'].default,
        );
      }
    });

    it('gives Kimi K3 its OWN measured spec, not the OpenAI family\'s', () => {
      // The whole reason this is a separate test: `openaiResponsesParams`
      // declares `temperature` unsupported, which is a measured fact about
      // GPT-5.6 and FALSE here — probed 2026-09-21 against
      // us.moonshotai.kimi-k3 in us-west-2, temperature is accepted. Borrowing
      // the family spec would have silently stripped a working parameter.
      const kimi = CURATED_BEDROCK_RESPONSES_MODELS.find(m => m.key === 'kimi-k3');
      const params = kimi!.template.supportedParams!.params;

      // 400 on 2: "This model accepts 'temperature' between 0 and 1."
      expect(params['temperature'].supported).toBe(true);
      expect(params['temperature'].min).toBe(0);
      expect(params['temperature'].max).toBe(1);

      // 400 on 0.9: "This model accepts 'top_p' only with the value 0.95."
      // Its sole legal value is what omitting it already gives you, so
      // declaring it supported would only enable a mid-stream 400.
      expect(params['top_p'].supported).toBe(false);

      // 400 on 1: "Expected a value >= 16, but got 1 instead." The family's
      // usual min of 1 would be a guaranteed 400 on this model.
      expect(params['max_tokens'].supported).toBe(true);
      expect(params['max_tokens'].min).toBe(16);

      // Same enum as the OpenAI family, but enumerated independently by this
      // model's own 400 on a bogus level.
      expect(params['reasoning_effort'].allowed?.join(',')).toBe(
        'none,low,medium,high,xhigh,max',
      );
      expect(params['reasoning_effort'].default).toBe('medium');
      expect(params['reasoning_effort'].allowed).toContain(
        params['reasoning_effort'].default,
      );
    });

    it('curates Kimi K3.1 on US CRIS, with its own probed spec and a max default', () => {
      // Probed 2026-11-15 against us.moonshotai.kimi-k3.1 in us-west-2. The
      // bounds match K3's; the default does not. Unset effort reasoned like
      // `max` (mean 628 vs 642 tokens), as the card says, where K3's unset
      // reasoned like `medium` — so pinning K3's default here would quietly
      // change the model's answers.
      const k31 = CURATED_BEDROCK_RESPONSES_MODELS.find(m => m.key === 'kimi-k3-1');
      const t = k31!.template;

      expect(t.modelId).toBe('us.moonshotai.kimi-k3.1');
      expect(t.providerName).toBe('Moonshot AI');
      expect(t.maxInputTokens).toBe(1_000_000);
      expect(t.inputPricePerMillionTokens).toBeCloseTo(4.4, 6);
      expect(t.outputPricePerMillionTokens).toBeCloseTo(22.0, 6);
      expect(t.cacheWritePricePerMillionTokens).toBeCloseTo(5.5, 6);
      expect(t.cacheReadPricePerMillionTokens).toBeCloseTo(0.22, 6);

      const params = t.supportedParams!.params;
      expect(params['temperature'].supported).toBe(true);
      expect(params['temperature'].max).toBe(1);
      expect(params['top_p'].supported).toBe(false);
      expect(params['max_tokens'].min).toBe(16);
      expect(params['reasoning_effort'].allowed?.join(',')).toBe(
        'none,low,medium,high,xhigh,max',
      );
      expect(params['reasoning_effort'].default).toBe('max');
    });

    it('never lets a non-OpenAI entry inherit the OpenAI parameter spec', () => {
      // A change-detector for the next model added to this transport: the
      // cheap move is to spread `openaiResponsesParams()` and move on, which
      // would declare temperature unsupported on a model that accepts it.
      for (const model of NON_OPENAI) {
        expect(
          model.template.supportedParams?.params['temperature'].supported,
          `${model.key} must declare its OWN temperature support`,
        ).toBe(true);
      }
    });

    it('curates GPT-6 Astra on the Short Context rate card', () => {
      // The 272K cap is covered by the family loop above; this pins the rates
      // that cap keeps correct. Geo CRIS Short Context is $11.00 / $55.00 —
      // Long Context (1.05M) is $22.00 / $82.50, and the tier is chosen by the
      // request's actual token count, so nothing but the cap keeps a single
      // flat rate per bucket true.
      const astra = CURATED_BEDROCK_RESPONSES_MODELS.find(m => m.key === 'gpt-6-astra');

      expect(astra?.template.modelId).toBe('us.openai.gpt-6-astra');
      expect(astra?.template.inputPricePerMillionTokens).toBeCloseTo(11.0, 6);
      expect(astra?.template.outputPricePerMillionTokens).toBeCloseTo(55.0, 6);
    });

    it('declares the output caps only the Astra and GPT-6.1 Sol cards publish', () => {
      // Astra's card publishes `Max output tokens: 128,000` and an April 30,
      // 2026 cutoff; GPT-6.1 Sol's publishes 131,072 and no cutoff. Every
      // GPT-5.6 card states neither, which is why the family default is null
      // for both. Inheriting the default would discard numbers AWS publishes.
      const PUBLISHED_CAPS: Record<string, number> = {
        'gpt-6-astra': 128_000,
        'gpt-6-1-sol': 131_072,
      };
      const astra = CURATED_BEDROCK_RESPONSES_MODELS.find(m => m.key === 'gpt-6-astra');
      expect(astra?.template.knowledgeCutoffDate).toBe('2026-04-30');

      for (const model of CURATED_BEDROCK_RESPONSES_MODELS) {
        const cap = PUBLISHED_CAPS[model.key] ?? null;
        expect(`${model.key}:${model.template.maxOutputTokens}`).toBe(`${model.key}:${cap}`);
        if (cap !== null) {
          expect(model.template.supportedParams?.params['max_tokens'].max, model.key).toBe(cap);
        }
      }
    });

    it('curates GPT-6.1 Sol on the US CRIS Short Context card', () => {
      // `bedrock-runtime` has no In-Region id for it, so `us.` is the cheapest
      // id dev's SCP lets us call. Same input and output rates as GPT-6 Sol.
      const sol = CURATED_BEDROCK_RESPONSES_MODELS.find(m => m.key === 'gpt-6-1-sol');

      expect(sol?.template.modelId).toBe('us.openai.gpt-6.1-sol');
      expect(sol?.template.inputPricePerMillionTokens).toBeCloseTo(2.2, 6);
      expect(sol?.template.outputPricePerMillionTokens).toBeCloseTo(11.0, 6);
      expect(sol?.template.cacheWritePricePerMillionTokens).toBeCloseTo(2.75, 6);
      expect(sol?.template.cacheReadPricePerMillionTokens).toBeCloseTo(0.11, 6);
    });
  });

  it('curates GPT-5.4 on Mantle with caching on and no write fee', () => {
    // Its model card publishes a cache-read rate with an em dash for cache
    // write. Inheriting mantleDefaults()' supportsCaching:false priced its
    // cached tokens at $0.00 while AWS billed them — the bug that had to be
    // fixed by hand in prod.
    const gpt54 = CURATED_MANTLE_MODELS.find(m => m.key === 'gpt-5-4');

    expect(gpt54?.template.supportsCaching).toBe(true);
    expect(gpt54?.template.cacheReadPricePerMillionTokens).toBeCloseTo(0.275, 6);
    expect(gpt54?.template.cacheWritePricePerMillionTokens).toBe(0);
  });

  describe('curated Nova 2 Sonic row', () => {
    // Voice mode's model. It is curated so voice sessions PRICE — with no
    // catalog row for its id every voice turn was $0 against quota — and it
    // is kept out of the chat picker by its SPEECH output modality.
    const sonic = CURATED_BEDROCK_MODELS.find(m => m.key === 'nova-2-sonic')!;

    it('names the id the voice agent connects with', () => {
      expect(sonic.template.modelId).toBe('amazon.nova-2-sonic-v1:0');
    });

    it('declares speech in its output modalities, which is what hides it from the picker', () => {
      expect(sonic.template.outputModalities).toContain('SPEECH');
      expect(sonic.template.inputModalities).toContain('SPEECH');
    });

    it('carries both rate cards: text on input/output, speech on its own fields', () => {
      // us-west-2, Price List API `AmazonBedrock`, 2026-09-30.
      expect(sonic.template.inputPricePerMillionTokens).toBeCloseTo(0.319, 6);
      expect(sonic.template.outputPricePerMillionTokens).toBeCloseTo(2.651, 6);
      expect(sonic.template.speechInputPricePerMillionTokens).toBeCloseTo(3.0, 6);
      expect(sonic.template.speechOutputPricePerMillionTokens).toBeCloseTo(12.0, 6);
    });

    it('has no prompt cache, so declares no cache rates', () => {
      expect(sonic.template.supportsCaching).toBe(false);
      expect(sonic.template.cacheWritePricePerMillionTokens).toBeUndefined();
      expect(sonic.template.cacheReadPricePerMillionTokens).toBeUndefined();
    });

    it('is the only curated row with speech rates', () => {
      const withSpeech = [
        ...CURATED_BEDROCK_MODELS,
        ...CURATED_MANTLE_MODELS,
        ...CURATED_BEDROCK_RESPONSES_MODELS,
      ].filter(m => m.template.speechInputPricePerMillionTokens != null);
      expect(withSpeech.map(m => m.key)).toEqual(['nova-2-sonic']);
    });
  });

  describe('curated picker placement', () => {
    const ALL = [
      ...CURATED_BEDROCK_MODELS,
      ...CURATED_MANTLE_MODELS,
      ...CURATED_BEDROCK_RESPONSES_MODELS,
    ];

    // Demoted = superseded by a newer sibling ON THE SAME PROVIDER SURFACE, or
    // specialist enough that it isn't a general chat default. Everything else
    // stays at the picker's top level. This list is a change-detector: adding a
    // model or re-ranking one should be a deliberate edit here, not a drift.
    //
    // "Same surface" is load-bearing. GPT-5.4 (mantle) looks superseded by the
    // GPT-5.6 family until you notice those are bedrock-responses — a different
    // provider an install may not use at all. Demoting it left Mantle with no
    // featured model but a specialist coding one, which the family check below
    // now catches. A template default cannot assume what else gets added.
    const DEMOTED = [
      // A covered model: added disabled, so Opus 5.5 stays the featured Opus.
      'claude-opus-5-6',
      // Answers file questions from memory; Sonnet 5.5 stays featured for now.
      'claude-sonnet-5-6',
      'claude-opus-4-7',
      // Superseded by Claude Sonnet 5.5 at the same Global rates.
      'claude-sonnet-5',
      'claude-sonnet-4-6',
      'qwen3-coder-30b',
      'gpt-5-5',
      'gpt-6-sol',
      'gpt-5-6-sol',
      'gpt-5-6-terra',
      'gpt-5-6-luna',
    ];

    it('demotes exactly the superseded and specialist models', () => {
      const demoted = ALL.filter(m => m.template.isFeatured === false)
        .map(m => m.key)
        .sort();
      expect(demoted).toEqual([...DEMOTED].sort());
    });

    it('leaves featured models undeclared so they inherit the backend default', () => {
      // `isFeatured` defaults true server-side. Featured rows say nothing
      // rather than `true`, so the default stays in exactly one place.
      for (const model of ALL) {
        if (DEMOTED.includes(model.key)) continue;
        expect(
          model.template.isFeatured,
          `${model.key} should not declare isFeatured`,
        ).toBeUndefined();
      }
    });

    it('keeps a featured model in every provider family', () => {
      // A catalog tab whose every entry is demoted would put an entire
      // provider behind the submenu, which is never the intent.
      for (const [label, group] of [
        ['bedrock', CURATED_BEDROCK_MODELS],
        ['mantle', CURATED_MANTLE_MODELS],
        ['bedrock-responses', CURATED_BEDROCK_RESPONSES_MODELS],
      ] as const) {
        const featured = group.filter(m => m.template.isFeatured !== false);
        expect(featured.length, `${label} must keep a featured model`).toBeGreaterThan(0);
      }
    });

    it('does not let two featured models both claim to be the most capable', () => {
      // GPT-6 Astra outranks (and out-prices) GPT-5.6 Sol in the same catalog,
      // so Sol's copy must not say "most capable".
      const featuredCopy = ALL.filter(m => m.template.isFeatured !== false)
        .map(m => m.template.shortDescription ?? '');
      const superlatives = featuredCopy.filter(d => /most capable/i.test(d));
      expect(superlatives).toEqual([]);
    });
  });
});
