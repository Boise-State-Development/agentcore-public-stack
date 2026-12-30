import { HttpErrorResponse } from '@angular/common/http';
import { TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { CompactionPreferenceComponent } from './compaction-preference.component';
import { CompactionPreferences, CompactionPreferencesService } from './compaction-preferences.service';

const at = (ceiling: number) => ({ ceiling, floor: null, hardCeiling: null, longContextCapped: false });
const PREFS: CompactionPreferences = {
  level: 'standard',
  source: 'builtin',
  savedLevel: null,
  defaultLevel: 'standard',
  userChoiceEnabled: true,
  allowedLevels: ['sooner', 'standard', 'later'],
  levelsApply: true,
  version: 0,
  models: [
    {
      modelId: 'haiku',
      modelName: 'Haiku',
      contextWindow: 100_000,
      levels: { sooner: at(25_000), standard: at(50_000), later: at(60_000) },
    },
  ],
};
const LATER: CompactionPreferences = { ...PREFS, level: 'later', source: 'user', savedLevel: 'later', version: 1 };

describe('CompactionPreferenceComponent', () => {
  let service: { load: ReturnType<typeof vi.fn>; save: ReturnType<typeof vi.fn> };

  beforeEach(() => {
    TestBed.resetTestingModule();
    service = { load: vi.fn().mockResolvedValue(PREFS), save: vi.fn().mockResolvedValue(LATER) };
    TestBed.configureTestingModule({
      imports: [CompactionPreferenceComponent],
      providers: [{ provide: CompactionPreferencesService, useValue: service }],
    });
  });

  async function render() {
    const fixture = TestBed.createComponent(CompactionPreferenceComponent);
    fixture.componentRef.setInput('modelId', 'haiku');
    const settle = async () => {
      fixture.detectChanges();
      // A macrotask, so a save that reloads (two awaited calls) has finished too.
      await new Promise((resolve) => setTimeout(resolve));
      fixture.detectChanges();
    };
    await settle();
    const el = fixture.nativeElement as HTMLElement;
    const radios = () => Array.from(el.querySelectorAll<HTMLInputElement>('input[type=radio]'));
    const checked = () => radios().find((r) => r.checked)?.value;
    const click = (value: string) => {
      radios().find((r) => r.value === value)!.click();
      fixture.detectChanges();
    };
    return { el, radios, checked, click, settle };
  }

  it('shows the level in force and what it means on the default model', async () => {
    const { el, checked } = await render();
    expect(checked()).toBe('standard');
    expect(el.textContent).toContain('Standard (default)');
    expect(el.textContent).toContain('On Haiku: summarizes after about 50K tokens.');
  });

  it('saves a pick at once, on the version it read', async () => {
    const { el, checked, click, settle } = await render();
    click('later');
    await settle();
    expect(service.save).toHaveBeenCalledWith('later', 0);
    expect(checked()).toBe('later');
    expect(el.textContent).toContain('about 60K tokens');
    expect(el.querySelector('[role=status]')?.textContent).toBe('Saved');
  });

  it('a pick made during a save goes next, on the new version', async () => {
    let finish!: (value: CompactionPreferences) => void;
    service.save.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    service.save.mockResolvedValueOnce({ ...LATER, level: 'sooner', savedLevel: 'sooner', version: 2 });
    const { checked, click, settle } = await render();
    click('later');
    click('standard');
    click('sooner');
    expect(service.save).toHaveBeenCalledTimes(1);
    finish(LATER);
    await settle();
    expect(service.save.mock.calls).toEqual([['later', 0], ['sooner', 1]]);
    expect(checked()).toBe('sooner');
  });

  it('puts the old choice back when a save fails', async () => {
    service.save.mockRejectedValue(new HttpErrorResponse({ status: 503 }));
    const { el, checked, click, settle } = await render();
    click('later');
    await settle();
    expect(checked()).toBe('standard');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Couldn’t save');
  });

  it('shows the latest after a conflict', async () => {
    service.save.mockRejectedValue(new HttpErrorResponse({ status: 409 }));
    const { el, checked, click, settle } = await render();
    service.load.mockResolvedValue(LATER);
    click('sooner');
    await settle();
    expect(checked()).toBe('later');
    expect(el.querySelector('[role=alert]')?.textContent).toContain('changed in another window');
  });

  it('says the organization set it when users can’t choose, and what became of their pick', async () => {
    service.load.mockResolvedValue({ ...PREFS, source: 'admin', savedLevel: 'later', userChoiceEnabled: false });
    const { el, radios } = await render();
    expect(radios()).toHaveLength(0);
    expect(el.textContent).toContain('Set by your organization');
    expect(el.textContent).toContain('You picked Later, which your organization doesn\'t offer right now.');
  });

  it('offers only the allowed levels', async () => {
    service.load.mockResolvedValue({ ...PREFS, allowedLevels: ['sooner', 'standard'] });
    const { radios } = await render();
    expect(radios().map((r) => r.value)).toEqual(['sooner', 'standard']);
  });

  it('offers a retry when it can’t load, and shows nothing when the server has it off', async () => {
    service.load.mockRejectedValueOnce(new HttpErrorResponse({ status: 503 }));
    const failed = await render();
    failed.el.querySelector('button')!.click();
    await failed.settle();
    expect(failed.checked()).toBe('standard');

    service.load.mockRejectedValue(new HttpErrorResponse({ status: 404 }));
    expect((await render()).el.textContent?.trim()).toBe('');
  });
});
