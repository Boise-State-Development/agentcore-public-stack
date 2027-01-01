import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { provideHttpClient } from '@angular/common/http';
import { signal } from '@angular/core';
import { provideRouter } from '@angular/router';
import { environment } from '../../../environments/environment';
import { ConfigService } from '../../services/config.service';
import { FEATURES } from '../../services/features';
import { SUPPRESS_ERROR_TOAST } from '../../auth/error.interceptor';
import { CompactionSettingsPage } from './compaction-settings.page';
import { CompactionSettings, CompactionSettingsResponse } from './models/compaction-settings.model';

const URL = 'http://localhost:8000/admin/compaction';

function response(
  settings: Partial<CompactionSettings> = {},
  overrides: Partial<CompactionSettingsResponse> = {},
): CompactionSettingsResponse {
  return {
    settings: {
      defaultLevel: 'standard',
      userChoiceEnabled: true,
      allowedLevels: ['sooner', 'standard', 'later'],
      levels: {},
      shared: { floorRatio: null, hardCeilingRatio: null, hardCeilingMultiplier: null, protectedTurns: null },
      longContext: { userOptInEnabled: false, ceilingCapTokens: null },
      version: 0,
      updatedAt: null,
      updatedBy: null,
      ...settings,
    },
    problem: null,
    levelsApply: true,
    levelValues: {
      sooner: { ceilingRatio: 0.4, ceilingCapTokens: 50_000 },
      standard: { ceilingRatio: 0.5, ceilingCapTokens: 100_000 },
      later: { ceilingRatio: 0.6, ceilingCapTokens: 200_000 },
    },
    sharedValues: { floorRatio: 0.25, hardCeilingRatio: 0.7, hardCeilingMultiplier: 1.5, protectedTurns: 3 },
    longContextCapTokens: 300_000,
    models: [
      {
        modelId: 'gpt',
        modelName: 'GPT-6.2 Sol',
        contextWindow: 1_000_000,
        levels: {
          sooner: { ceiling: 50_000, floor: 12_500, hardCeiling: 75_000, longContextCapped: false },
          standard: { ceiling: 100_000, floor: 25_000, hardCeiling: 150_000, longContextCapped: false },
          later: { ceiling: 181_332, floor: 45_333, hardCeiling: 271_999, longContextCapped: true },
        },
      },
    ],
    ...overrides,
  };
}

describe('CompactionSettingsPage', () => {
  let fixture: ComponentFixture<CompactionSettingsPage>;
  let httpMock: HttpTestingController;
  let el: HTMLElement;

  const settle = async () => {
    await fixture.whenStable();
    fixture.detectChanges();
  };
  const button = (label: string) =>
    [...el.querySelectorAll('button')].find(b => b.textContent?.trim().startsWith(label));
  const radio = (level: string) => el.querySelector<HTMLInputElement>(`input[type=radio][value=${level}]`)!;
  const field = (id: string) => el.querySelector<HTMLInputElement>(`[id="compaction-${id}"]`)!;
  const type = async (id: string, value: string) => {
    field(id).value = value;
    field(id).dispatchEvent(new Event('input'));
    await settle();
  };
  const load = async (body: CompactionSettingsResponse) => {
    fixture.detectChanges();
    httpMock.expectOne(URL).flush(body);
    await settle();
  };

  beforeEach(() => {
    TestBed.configureTestingModule({
      imports: [CompactionSettingsPage],
      providers: [
        provideHttpClient(),
        provideHttpClientTesting(),
        provideRouter([]),
        { provide: ConfigService, useValue: { appApiUrl: signal('http://localhost:8000') } },
        { provide: FEATURES, useValue: { ...environment.features, compactionSettings: true } },
      ],
    });
    httpMock = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(CompactionSettingsPage);
    el = fixture.nativeElement;
  });

  afterEach(() => httpMock.verify());

  it('shows the stored default and has nothing to save', async () => {
    await load(response({ defaultLevel: 'later' }));
    expect(radio('later').checked).toBe(true);
    expect(button('Save')!.disabled).toBe(true);
    expect(button('Discard')).toBeUndefined();
  });

  it('saves a new default level on the version it read', async () => {
    await load(response({ version: 4 }));
    radio('sooner').click();
    await settle();
    button('Save')!.click();
    const req = httpMock.expectOne({ url: URL, method: 'PUT' });
    expect(req.request.body).toEqual({
      defaultLevel: 'sooner',
      userChoiceEnabled: true,
      allowedLevels: ['sooner', 'standard', 'later'],
      levels: {},
      shared: {},
      longContext: { userOptInEnabled: false, ceilingCapTokens: null },
      version: 4,
    });
    req.flush(response({ defaultLevel: 'sooner', version: 5 }));
    await settle();
    expect(el.textContent).toContain('Saved');
    expect(button('Save')!.disabled).toBe(true);
  });

  it('allows a level when it becomes the default, and locks it', async () => {
    await load(response({ allowedLevels: ['standard'] }));
    radio('later').click();
    await settle();
    const allow = field('allow-later');
    expect(allow.checked).toBe(true);
    expect(allow.disabled).toBe(true);
    expect(field('allow-sooner').checked).toBe(false);
  });

  it('hides the levels users may pick when they cannot choose', async () => {
    await load(response({ userChoiceEnabled: false }));
    expect(field('allow-sooner')).toBeNull();
  });

  it('sends a percentage as a ratio and shows the running number as the placeholder', async () => {
    await load(response());
    expect(field('sooner.ceilingRatio').placeholder).toBe('40');
    expect(field('shared.floorRatio').placeholder).toBe('25');
    await type('sooner.ceilingRatio', '29');
    await type('shared.protectedTurns', '4');
    button('Save')!.click();
    const req = httpMock.expectOne({ url: URL, method: 'PUT' });
    expect(req.request.body.levels).toEqual({ sooner: { ceilingRatio: 0.29 } });
    expect(req.request.body.shared).toEqual({ protectedTurns: 4 });
    req.flush(response({ version: 1 }));
    await settle();
  });

  it('refuses a number outside its range before sending it', async () => {
    await load(response());
    await type('later.ceilingCapTokens', '10');
    expect(el.textContent).toContain('Enter 20,000 to 500,000.');
    expect(field('later.ceilingCapTokens').getAttribute('aria-invalid')).toBe('true');
    expect(button('Save')!.disabled).toBe(true);
  });

  it('never shows an overridden number as the deployment default', async () => {
    await load(response({ levels: { sooner: { ceilingRatio: 0.2 } }, version: 1 }));
    expect(field('sooner.ceilingRatio').value).toBe('20');
    await type('sooner.ceilingRatio', '');
    expect(field('sooner.ceilingRatio').placeholder).toBe('Default');
  });

  it('resets the numbers, and only when nothing is unsaved', async () => {
    await load(response({ levels: { sooner: { ceilingRatio: 0.2 } }, version: 2 }));
    radio('later').click();
    await settle();
    expect(button('Reset')!.disabled).toBe(true);
    button('Discard')!.click();
    await settle();
    button('Reset')!.click();
    const req = httpMock.expectOne(`${URL}/overrides?version=2`);
    expect(req.request.method).toBe('DELETE');
    req.flush(response({ version: 3 }));
    await settle();
    expect(button('Reset')).toBeUndefined();
  });

  it('offers a reload when someone else saved first', async () => {
    await load(response({ version: 1 }));
    radio('sooner').click();
    await settle();
    button('Save')!.click();
    const save = httpMock.expectOne({ url: URL, method: 'PUT' });
    expect(save.request.context.get(SUPPRESS_ERROR_TOAST)).toBe(true);
    save.flush({ detail: 'Compaction settings changed since you opened them.' }, { status: 409, statusText: 'Conflict' });
    await settle();
    expect(el.querySelector('[role=alert]')!.textContent).toContain('changed since you opened them');
    button('Reload')!.click();
    await new Promise(resolve => setTimeout(resolve));
    fixture.detectChanges();
    httpMock.expectOne({ url: URL, method: 'GET' }).flush(response({ defaultLevel: 'later', version: 2 }));
    await settle();
    expect(radio('later').checked).toBe(true);
    expect(el.querySelector('[role=alert]')).toBeNull();
  });

  describe('long context', () => {
    const offering = (passesLine: boolean): Partial<CompactionSettingsResponse> => {
      const [model] = response().models;
      return {
        models: [
          { ...model, longContext: { contextWindow: 1_000_000, ceiling: 300_000, floor: 75_000, hardCeiling: 450_000, passesLine } },
        ],
      };
    };
    const cap = 'longContext.ceilingCapTokens';

    it('is off until an admin turns it on, and saves the switch with its number', async () => {
      await load(response({ version: 2 }, offering(true)));
      expect(field('long-context').checked).toBe(false);
      expect(field(cap)).toBeNull();
      expect(el.querySelector('tbody')!.textContent).not.toContain('Long context');

      field('long-context').click();
      await settle();
      expect(el.querySelector('[data-testid=long-context-models]')!.textContent).toContain('GPT-6.2 Sol');
      expect(field(cap).placeholder).toBe('300000');
      await type(cap, '400000');
      button('Save')!.click();
      const req = httpMock.expectOne({ url: URL, method: 'PUT' });
      expect(req.request.body.longContext).toEqual({ userOptInEnabled: true, ceilingCapTokens: 400_000 });
      req.flush(
        response({ version: 3, longContext: { userOptInEnabled: true, ceilingCapTokens: 400_000 } }, offering(true)),
      );
      await settle();
      expect(button('Save')!.disabled).toBe(true);
      expect(field(cap).value).toBe('400000');
      expect(el.querySelector('tbody')!.textContent).toContain('Long context: 300,000');
      // Not one of the advanced numbers, which have their own reset.
      expect(button('Reset')).toBeUndefined();
    });

    it('says when no enabled model would offer it', async () => {
      await load(response({ longContext: { userOptInEnabled: true, ceilingCapTokens: null } }, offering(false)));
      expect(el.querySelector('[data-testid=long-context-models]')!.textContent).toContain('No enabled model offers this yet');
    });

    it('never lets a hidden number block Save', async () => {
      await load(response({ longContext: { userOptInEnabled: true, ceilingCapTokens: null } }, offering(true)));
      await type(cap, '5');
      expect(button('Save')!.disabled).toBe(true);
      field('long-context').click();
      await settle();
      expect(button('Save')!.disabled).toBe(false);
    });
  });

  it('previews each model and marks a level held under the long-prompt price', async () => {
    await load(response());
    const row = el.querySelector('tbody tr')!;
    expect(row.textContent).toContain('GPT-6.2 Sol');
    expect(row.textContent).toContain('181,332');
    expect(row.textContent).toContain('Kept under the long-prompt price');
  });

  it('says when the stored settings are ignored and when levels have no effect', async () => {
    await load(response({}, { problem: 'Bad order.', levelsApply: false }));
    expect(el.textContent).toContain("The saved settings can't be used");
    expect(el.textContent).toContain('Bad order.');
    expect(el.textContent).toContain('Levels have no effect here');
  });
});

describe('the Compaction tab', () => {
  it.each([true, false])('is offered only while the feature is on (%s)', async on => {
    const { ModelsTabsComponent } = await import('./components/models-tabs.component');
    TestBed.configureTestingModule({
      imports: [ModelsTabsComponent],
      providers: [
        provideRouter([]),
        { provide: FEATURES, useValue: { ...environment.features, compactionSettings: on } },
      ],
    });
    const tabs = TestBed.createComponent(ModelsTabsComponent);
    tabs.detectChanges();
    expect(tabs.nativeElement.textContent.includes('Compaction')).toBe(on);
  });
});
