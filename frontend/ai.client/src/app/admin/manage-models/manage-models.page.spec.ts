import { describe, it, expect, beforeEach, vi } from 'vitest';
import { TestBed } from '@angular/core/testing';
import { signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { Dialog } from '@angular/cdk/dialog';
import { of } from 'rxjs';
import { ManageModelsPage } from './manage-models.page';
import { ManagedModelsService } from './services/managed-models.service';
import { ModelLifecycleService } from './services/model-lifecycle.service';
import { ManagedModel } from './models/managed-model.model';
import { lifecycleCheckStatus } from './models/model-lifecycle.model';
import type { ModelLifecycleNotice } from './models/model-lifecycle.model';

function lifecycleStub(notices: ModelLifecycleNotice[] = [], untracked: string[] = []) {
  return {
    needsAction: signal(notices.filter(n => n.needsAction)),
    untracked: signal(untracked),
    checkStatus: signal({ text: 'AWS retirement dates last checked today.', overdue: false }),
    byModelId: signal(new Map(notices.map(n => [n.modelId, n]))),
    reload: vi.fn(),
  };
}

function model(overrides: Partial<ManagedModel> = {}): ManagedModel {
  return {
    id: 'row-1',
    modelId: 'global.anthropic.claude-fable-5-2',
    modelName: 'Claude Fable 5.2',
    provider: 'bedrock',
    providerName: 'Anthropic',
    inputModalities: ['TEXT'],
    outputModalities: ['TEXT'],
    maxInputTokens: 1_000_000,
    maxOutputTokens: 128_000,
    allowedAppRoles: [],
    availableToRoles: [],
    enabled: false,
    inputPricePerMillionTokens: 8,
    outputPricePerMillionTokens: 40,
    supportsCaching: true,
    isDefault: false,
    effectiveDataHandling: 'provider_review',
    dataHandlingNoticeText: 'Kept for up to 30 days.',
    ...overrides,
  };
}

describe('ManageModelsPage: enabling a model kept for provider review', () => {
  let updateModel: ReturnType<typeof vi.fn>;
  let open: ReturnType<typeof vi.fn>;
  let answer: boolean;

  function setup(models: ManagedModel[]) {
    updateModel = vi.fn(async () => models[0]);
    answer = true;
    open = vi.fn(() => ({ closed: of(answer) }));
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: Dialog, useValue: { open } },
        { provide: ModelLifecycleService, useValue: lifecycleStub() },
        {
          provide: ManagedModelsService,
          useValue: {
            getManagedModels: () => models,
            modelsResource: { isLoading: signal(false), error: signal(null), reload: vi.fn() },
            updateModel,
            reorderModels: vi.fn(),
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(ManageModelsPage);
    fixture.detectChanges();
    return fixture;
  }

  function toggle(fixture: ReturnType<typeof setup>, name: string): HTMLButtonElement {
    return fixture.nativeElement.querySelector(`button[aria-label="Enable ${name}"], button[aria-label="Disable ${name}"]`);
  }

  beforeEach(() => TestBed.resetTestingModule());

  it('badges the row', () => {
    const fixture = setup([model()]);
    expect(fixture.nativeElement.textContent).toContain('Kept for review');
  });

  it('asks first, then sends the acknowledgement', async () => {
    const fixture = setup([model()]);
    toggle(fixture, 'Claude Fable 5.2').click();
    await vi.waitFor(() => expect(updateModel).toHaveBeenCalled());
    expect(open).toHaveBeenCalledTimes(1);
    expect(updateModel).toHaveBeenCalledWith('row-1', { enabled: true, acknowledgeDataHandling: true });
  });

  it('changes nothing when the admin cancels', async () => {
    const fixture = setup([model()]);
    answer = false;
    toggle(fixture, 'Claude Fable 5.2').click();
    await vi.waitFor(() => expect(open).toHaveBeenCalled());
    await Promise.resolve();
    expect(updateModel).not.toHaveBeenCalled();
  });

  it('disabling, or a standard model, asks nothing', async () => {
    const fixture = setup([
      model({ enabled: true }),
      model({ id: 'row-2', modelId: 'us.anthropic.claude-opus-5-5', modelName: 'Opus', effectiveDataHandling: 'standard' }),
    ]);
    toggle(fixture, 'Claude Fable 5.2').click();
    toggle(fixture, 'Opus').click();
    await vi.waitFor(() => expect(updateModel).toHaveBeenCalledTimes(2));
    expect(open).not.toHaveBeenCalled();
    expect(updateModel).toHaveBeenCalledWith('row-1', { enabled: false });
    expect(updateModel).toHaveBeenCalledWith('row-2', { enabled: true });
  });
});

describe('ManageModelsPage: models AWS is retiring', () => {
  const legacy: ModelLifecycleNotice = {
    modelId: 'us.anthropic.claude-sonnet-4-5',
    name: 'Claude Sonnet 4.5',
    inCatalog: true,
    state: 'legacy',
    needsAction: true,
    message: 'AWS ends this model on April 8, 2027. Mark it deprecated and choose a replacement.',
  };

  function render(notices: ModelLifecycleNotice[], untracked: string[] = []): HTMLElement {
    const models = [model({ modelId: legacy.modelId, modelName: legacy.name })];
    const lifecycle = lifecycleStub(notices, untracked);
    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        { provide: Dialog, useValue: { open: vi.fn() } },
        { provide: ModelLifecycleService, useValue: lifecycle },
        {
          provide: ManagedModelsService,
          useValue: {
            getManagedModels: () => models,
            modelsResource: { isLoading: signal(false), error: signal(null), reload: vi.fn() },
          },
        },
      ],
    });
    const fixture = TestBed.createComponent(ManageModelsPage);
    fixture.detectChanges();
    expect(lifecycle.reload).toHaveBeenCalledOnce();
    return fixture.nativeElement;
  }

  const panel = (el: HTMLElement) => el.querySelector('section[aria-labelledby="aws-retiring-heading"]');

  it('badges the row and says what to do', () => {
    const el = render([legacy]);
    expect(el.querySelector('li')?.closest('section')).toBe(panel(el));
    expect(panel(el)?.textContent).toContain('April 8, 2027');
    expect(el.querySelector(`span[title="${legacy.message}"]`)?.textContent).toBe('AWS Legacy');
  });

  it('keeps the badge but drops the panel once a retirement is planned', () => {
    const el = render([{ ...legacy, needsAction: false }]);
    expect(panel(el)).toBeNull();
    expect(el.textContent).toContain('AWS Legacy');
  });

  it('lists a model only code names, with its id', () => {
    const el = render([
      { ...legacy, modelId: 'amazon.titan-embed-text-v2:0', name: 'Knowledge base embeddings', inCatalog: false },
    ]);
    expect(panel(el)?.textContent).toContain('Knowledge base embeddings');
    expect(panel(el)?.textContent).toContain('amazon.titan-embed-text-v2:0');
  });

  it('says which models it cannot watch, and shows nothing when all is well', () => {
    expect(render([], ['Gemma 4 31B']).textContent).toContain('no retirement dates for Gemma 4 31B');
    expect(render([]).textContent).not.toContain('no retirement dates');
  });

  it('shows when the check last ran, and warns once it has missed a day', () => {
    expect(render([]).textContent).toContain('last checked today');
    const checkedAt = '2026-12-30T08:00:00+00:00';
    expect(lifecycleCheckStatus(checkedAt, new Date('2026-12-31T09:30:00Z')).overdue).toBe(false);
    const stopped = lifecycleCheckStatus(checkedAt, new Date('2027-01-02T09:00:00Z'));
    expect(stopped.overdue).toBe(true);
    expect(stopped.text).toContain('may have stopped');
    expect(lifecycleCheckStatus(null, new Date()).text).toContain('not been checked yet');
  });
});
