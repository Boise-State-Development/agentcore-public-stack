import { TestBed, ComponentFixture } from '@angular/core/testing';
import { describe, it, expect, afterEach, vi } from 'vitest';
import { provideRouter, ActivatedRoute } from '@angular/router';
import { HttpErrorResponse } from '@angular/common/http';
import { signal } from '@angular/core';
import { of } from 'rxjs';
import { ScheduleFormPage, budgetNumber, scheduleSaveError } from './schedule-form.page';
import { ScheduleService } from '../services/schedule.service';
import { ScheduleApiService } from '../services/schedule-api.service';
import { RunNowService } from '../services/run-now.service';
import { AgentService } from '../../agents/services/agent.service';
import { ToolService } from '../../services/tool/tool.service';
import { ToastService } from '../../services/toast/toast.service';
import { FEATURES } from '../../services/features';
import { ModelService } from '../../session/services/model/model.service';
import { ProjectApiService } from '../../projects/services/project-api.service';
import { ScheduledPrompt, ScheduleRun } from '../models/schedule.model';
import { BUDGET_REQUIRED_MESSAGE } from '../schedule-budget';

/**
 * Slice 4 on the schedule form (docs/specs/proactive-trust.md §3.1, §4.2–§4.4): the daily budget
 * with its projection, the 60-minute rule worded for a person, and a watcher's standing
 * instructions. All of it only while `features.proactiveRuns` is on, for a personal schedule.
 */

const MODELS = [
  { modelId: 'us.small', modelName: 'Small Model', providerName: 'Bedrock', inputPricePerMillionTokens: 1, isDefault: true },
  { modelId: 'us.big', modelName: 'Big Model', providerName: 'Bedrock', inputPricePerMillionTokens: 10, isDefault: false },
];

function stubSchedule(overrides: Partial<ScheduledPrompt> = {}): ScheduledPrompt {
  return {
    scheduleId: 'sched-1',
    assistantId: null,
    label: 'Inbox watch',
    promptText: 'Check my notifications',
    cadence: 'interval',
    hourLocal: 0,
    weekday: null,
    intervalValue: 30,
    intervalUnit: 'minutes',
    timezone: 'UTC',
    state: 'active',
    runsToday: 0,
    maxRunsPerDay: 52,
    enabledTools: null,
    deliverEmail: false,
    mode: 'watch',
    modelId: 'us.small',
    maxCostPerDay: 0.5,
    standingInstructions: 'Never tell me about Dependabot.',
    createdAt: '2026-11-25T00:00:00Z',
    updatedAt: '2026-11-25T00:00:00Z',
    ...overrides,
  };
}

function run(costUsd: number | null, minutesAgo: number): ScheduleRun {
  return {
    runId: `run-${minutesAgo}`,
    scheduleId: 'sched-1',
    status: 'quiet',
    itemCount: 0,
    finishedAt: new Date(Date.now() - minutesAgo * 60_000).toISOString(),
    inputTokens: 0,
    outputTokens: 0,
    cacheReadTokens: 0,
    costUsd,
  };
}

describe('ScheduleFormPage — budget and standing instructions', () => {
  let fixture: ComponentFixture<ScheduleFormPage>;
  let component: ScheduleFormPage;
  let el: HTMLElement;
  let scheduleService: {
    getSchedule: ReturnType<typeof vi.fn>;
    createSchedule: ReturnType<typeof vi.fn>;
    updateSchedule: ReturnType<typeof vi.fn>;
  };
  let toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn>; info: ReturnType<typeof vi.fn> };

  async function mount(opts: {
    proactiveRuns: boolean;
    standingThreads?: boolean;
    scheduleId?: string | null;
    loaded?: ScheduledPrompt;
    runs?: ScheduleRun[];
  }): Promise<void> {
    TestBed.resetTestingModule();
    scheduleService = {
      getSchedule: vi.fn().mockResolvedValue(opts.loaded ?? stubSchedule()),
      createSchedule: vi.fn().mockResolvedValue(stubSchedule()),
      updateSchedule: vi.fn().mockResolvedValue(stubSchedule()),
    };
    toast = { success: vi.fn(), error: vi.fn(), info: vi.fn() };
    const providers: unknown[] = [
      provideRouter([{ path: 'schedules', children: [] }]),
      { provide: ScheduleService, useValue: scheduleService },
      { provide: RunNowService, useValue: { run: vi.fn(), running: signal(false) } },
      { provide: AgentService, useValue: { agents$: signal([]), loadAgents: vi.fn().mockResolvedValue(undefined) } },
      { provide: ToolService, useValue: { tools: signal([]), initialized: signal(true), loadTools: vi.fn() } },
      { provide: ToastService, useValue: toast },
      {
        provide: FEATURES,
        useValue: { proactiveRuns: opts.proactiveRuns, projects: true, standingThreads: opts.standingThreads ?? false },
      },
      { provide: ProjectApiService, useValue: { get: vi.fn(), schedule: vi.fn() } },
      { provide: ScheduleApiService, useValue: { runs: vi.fn().mockReturnValue(of({ runs: opts.runs ?? [] })) } },
      {
        provide: ActivatedRoute,
        useValue: {
          snapshot: {
            paramMap: { get: (key: string) => (key === 'scheduleId' ? (opts.scheduleId ?? null) : null) },
            queryParamMap: { get: () => null },
          },
        },
      },
      {
        provide: ModelService,
        useValue: {
          availableModels: signal(MODELS),
          modelsLoading: signal(false),
          modelNameFor: (id: string) => MODELS.find((m) => m.modelId === id)?.modelName ?? null,
        },
      },
    ];
    TestBed.configureTestingModule({ providers: providers as never[] });
    fixture = TestBed.createComponent(ScheduleFormPage);
    component = fixture.componentInstance;
    el = fixture.nativeElement;
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  function fillBasics(): void {
    component.form.patchValue({ label: 'Inbox watch', promptText: 'Check my notifications', timezone: 'UTC' });
  }

  function everyMinutes(minutes: number): void {
    component.form.controls.cadence.setValue('interval');
    component.form.patchValue({ intervalValue: minutes, intervalUnit: 'minutes' });
  }

  afterEach(() => TestBed.resetTestingModule());

  describe('with the flag off', () => {
    it('offers neither field and sends neither', async () => {
      await mount({ proactiveRuns: false });
      expect(el.querySelector('#schedule-budget')).toBeNull();
      expect(el.querySelector('#schedule-instructions')).toBeNull();
      fillBasics();
      component.form.patchValue({ maxCostPerDay: 2, standingInstructions: 'x' });
      await component.onSubmit();
      const [request] = scheduleService.createSchedule.mock.calls[0];
      expect(Object.keys(request)).not.toContain('maxCostPerDay');
      expect(Object.keys(request)).not.toContain('standingInstructions');
    });
  });

  describe('the budget', () => {
    it('is optional on a daily schedule and says what it does', async () => {
      await mount({ proactiveRuns: true });
      const input = el.querySelector('#schedule-budget') as HTMLInputElement;
      expect(input).not.toBeNull();
      expect(el.querySelector('label[for="schedule-budget"]')!.textContent).toContain('(optional)');
      expect(el.querySelector('#schedule-budget-help')!.textContent).toContain('waits until midnight');
    });

    it('is required under 60 minutes, and an empty one on create leaves it to the default', async () => {
      await mount({ proactiveRuns: true });
      fillBasics();
      everyMinutes(15);
      fixture.detectChanges();
      expect(el.querySelector('label[for="schedule-budget"]')!.textContent).toContain('(required)');
      expect(el.querySelector('#schedule-budget-help')!.textContent).toContain('Leave it empty to start with the default budget');

      await component.onSubmit();
      const [request] = scheduleService.createSchedule.mock.calls[0];
      expect(Object.keys(request)).not.toContain('maxCostPerDay');
      expect(el.querySelector('[data-testid="budget-error"]')).toBeNull();
    });

    it('sends the budget on create', async () => {
      await mount({ proactiveRuns: true });
      fillBasics();
      component.form.controls.maxCostPerDay.setValue(0.25);
      await component.onSubmit();
      expect(scheduleService.createSchedule.mock.calls[0][0].maxCostPerDay).toBe(0.25);
    });

    it('refuses to clear the budget of a short schedule, in words, without asking the server', async () => {
      await mount({ proactiveRuns: true, scheduleId: 'sched-1' });
      component.form.controls.maxCostPerDay.setValue(null);
      await component.onSubmit();
      fixture.detectChanges();
      expect(scheduleService.updateSchedule).not.toHaveBeenCalled();
      expect(el.querySelector('[data-testid="budget-error"]')!.textContent).toContain(BUDGET_REQUIRED_MESSAGE);
      expect((el.querySelector('#schedule-budget') as HTMLInputElement).getAttribute('aria-invalid')).toBe('true');
    });

    it('clears the budget of an hourly schedule with an explicit null', async () => {
      await mount({
        proactiveRuns: true,
        scheduleId: 'sched-1',
        loaded: stubSchedule({ intervalValue: 2, intervalUnit: 'hours' }),
      });
      component.form.controls.maxCostPerDay.setValue(null);
      await component.onSubmit();
      const [, request] = scheduleService.updateSchedule.mock.calls[0];
      expect('maxCostPerDay' in request).toBe(true);
      expect(request.maxCostPerDay).toBeNull();
    });

    it('sends the budget only when it changed', async () => {
      await mount({ proactiveRuns: true, scheduleId: 'sched-1' });
      await component.onSubmit();
      expect(Object.keys(scheduleService.updateSchedule.mock.calls[0][1])).not.toContain('maxCostPerDay');

      component.form.controls.maxCostPerDay.setValue(1);
      await component.onSubmit();
      expect(scheduleService.updateSchedule.mock.calls[1][1].maxCostPerDay).toBe(1);
    });

    it('refuses a budget of zero or over the cap', async () => {
      await mount({ proactiveRuns: true });
      fillBasics();
      component.form.controls.maxCostPerDay.setValue(0);
      await component.onSubmit();
      expect(component.budgetError()).toContain('more than $0');
      component.form.controls.maxCostPerDay.setValue(5000);
      await component.onSubmit();
      expect(component.budgetError()).toContain('$1,000');
      expect(scheduleService.createSchedule).not.toHaveBeenCalled();
    });

    it('words the server’s 60-minute refusal the same way', async () => {
      await mount({ proactiveRuns: true });
      fillBasics();
      scheduleService.createSchedule.mockRejectedValue(
        new HttpErrorResponse({
          status: 422,
          error: { detail: 'maxCostPerDay is required for a schedule that runs more often than every 60 minutes.' },
        }),
      );
      await component.onSubmit();
      expect(toast.error).toHaveBeenCalledWith('Could not save schedule', BUDGET_REQUIRED_MESSAGE);
      expect(component.budgetError()).toBe(BUDGET_REQUIRED_MESSAGE);
    });
  });

  describe('the projection', () => {
    it('estimates from ~6k tokens a run at the model’s input rate before it has runs', async () => {
      await mount({ proactiveRuns: true });
      everyMinutes(15);
      component.form.controls.modelId.setValue('us.big');
      fixture.detectChanges();
      // 6,000 tokens × $10/MTok = $0.06 a run; 96 runs = $5.76 a day.
      const line = el.querySelector('[data-testid="budget-projection"]')!.textContent!;
      expect(line).toContain('About $5.76 a day at this interval on Big Model');
      expect(line).toContain('estimate');
    });

    it('uses the default model’s rate when it names none', async () => {
      await mount({ proactiveRuns: true });
      everyMinutes(60);
      fixture.detectChanges();
      // 6,000 × $1/MTok × 24 = $0.144.
      expect(component.projection()?.sentence).toContain('About $0.14 a day at this interval on Small Model');
    });

    it('uses the median of its own runs once it has some, and warns when that passes the budget', async () => {
      await mount({
        proactiveRuns: true,
        scheduleId: 'sched-1',
        runs: [run(0.01, 10), run(0.02, 40), run(0.03, 70), run(null, 100)],
      });
      fixture.detectChanges();
      // Median $0.02 × 48 runs a day (every 30 minutes) = $0.96, over the $0.50 budget.
      const line = el.querySelector('[data-testid="budget-projection"]')!.textContent!;
      expect(line).toContain('About $0.96 a day at this interval, from its last 3 runs.');
      expect(line).toContain('more than this budget');
    });
  });

  describe('standing instructions', () => {
    it('are offered for a watcher only, with a character count', async () => {
      await mount({ proactiveRuns: true });
      expect(el.querySelector('#schedule-instructions')).toBeNull();
      component.form.controls.mode.setValue('watch');
      component.form.controls.standingInstructions.setValue('Always tell me about reviews.');
      fixture.detectChanges();
      const area = el.querySelector('#schedule-instructions') as HTMLTextAreaElement;
      expect(area.getAttribute('maxlength')).toBe('2000');
      expect(area.getAttribute('aria-describedby')).toContain('schedule-instructions-count');
      expect(el.querySelector('[data-testid="instructions-count"]')!.textContent).toContain('29 of 2000 characters');
    });

    it('are sent, trimmed, on a watcher’s create and never on a standard one', async () => {
      await mount({ proactiveRuns: true });
      fillBasics();
      component.form.controls.standingInstructions.setValue('  Only reviews.  ');
      await component.onSubmit();
      expect(Object.keys(scheduleService.createSchedule.mock.calls[0][0])).not.toContain('standingInstructions');

      component.form.controls.mode.setValue('watch');
      await component.onSubmit();
      expect(scheduleService.createSchedule.mock.calls[1][0].standingInstructions).toBe('Only reviews.');
    });

    it('load into the edit form, and an edit sends them only when they changed, null to clear', async () => {
      await mount({ proactiveRuns: true, scheduleId: 'sched-1' });
      expect(component.form.controls.standingInstructions.value).toBe('Never tell me about Dependabot.');
      await component.onSubmit();
      expect(Object.keys(scheduleService.updateSchedule.mock.calls[0][1])).not.toContain('standingInstructions');

      component.form.controls.standingInstructions.setValue('');
      await component.onSubmit();
      expect(scheduleService.updateSchedule.mock.calls[1][1].standingInstructions).toBeNull();
    });
  });

  describe('include held items (hold-for-brief-and-daily-limit §3.3)', () => {
    it('is offered for a watcher only, as a labelled checkbox', async () => {
      await mount({ proactiveRuns: true });
      expect(el.querySelector('#schedule-include-held')).toBeNull();
      component.form.controls.mode.setValue('watch');
      fixture.detectChanges();
      const box = el.querySelector('#schedule-include-held') as HTMLInputElement;
      expect(box.type).toBe('checkbox');
      expect(box.getAttribute('aria-describedby')).toBe('schedule-include-held-help');
      expect(el.querySelector('label[for="schedule-include-held"]')!.textContent).toContain(
        'Include what I haven’t opened since the last run',
      );
    });

    it('is never offered or sent while the flag is off', async () => {
      await mount({ proactiveRuns: false });
      expect(el.querySelector('#schedule-include-held')).toBeNull();
      fillBasics();
      component.form.controls.includeHeld.setValue(true);
      await component.onSubmit();
      expect(Object.keys(scheduleService.createSchedule.mock.calls[0][0])).not.toContain('includeHeld');
    });

    it('is sent on a watcher’s create only when ticked, and never on a standard one', async () => {
      await mount({ proactiveRuns: true });
      fillBasics();
      component.form.controls.includeHeld.setValue(true);
      await component.onSubmit();
      expect(Object.keys(scheduleService.createSchedule.mock.calls[0][0])).not.toContain('includeHeld');

      component.form.controls.mode.setValue('watch');
      await component.onSubmit();
      expect(scheduleService.createSchedule.mock.calls[1][0].includeHeld).toBe(true);

      component.form.controls.includeHeld.setValue(false);
      await component.onSubmit();
      expect(Object.keys(scheduleService.createSchedule.mock.calls[2][0])).not.toContain('includeHeld');
    });

    it('loads into the edit form, and an edit sends it only when it changed', async () => {
      await mount({ proactiveRuns: true, scheduleId: 'sched-1', loaded: stubSchedule({ includeHeld: true }) });
      expect(component.form.controls.includeHeld.value).toBe(true);
      await component.onSubmit();
      expect(Object.keys(scheduleService.updateSchedule.mock.calls[0][1])).not.toContain('includeHeld');

      component.form.controls.includeHeld.setValue(false);
      await component.onSubmit();
      expect(scheduleService.updateSchedule.mock.calls[1][1].includeHeld).toBe(false);
    });
  });
});

describe('ScheduleFormPage — post to my thread (chief-of-staff-thread.md §11)', () => {
  let fixture: ComponentFixture<ScheduleFormPage>;
  let component: ScheduleFormPage;
  let el: HTMLElement;
  let scheduleService: {
    getSchedule: ReturnType<typeof vi.fn>;
    createSchedule: ReturnType<typeof vi.fn>;
    updateSchedule: ReturnType<typeof vi.fn>;
  };

  async function mount(opts: { standingThreads: boolean; scheduleId?: string | null; loaded?: ScheduledPrompt }): Promise<void> {
    TestBed.resetTestingModule();
    scheduleService = {
      getSchedule: vi.fn().mockResolvedValue(opts.loaded ?? stubSchedule()),
      createSchedule: vi.fn().mockResolvedValue(stubSchedule()),
      updateSchedule: vi.fn().mockResolvedValue(stubSchedule()),
    };
    TestBed.configureTestingModule({
      providers: [
        provideRouter([{ path: 'schedules', children: [] }]),
        { provide: ScheduleService, useValue: scheduleService },
        { provide: RunNowService, useValue: { run: vi.fn(), running: signal(false) } },
        { provide: AgentService, useValue: { agents$: signal([]), loadAgents: vi.fn().mockResolvedValue(undefined) } },
        { provide: ToolService, useValue: { tools: signal([]), initialized: signal(true), loadTools: vi.fn() } },
        { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn(), info: vi.fn() } },
        { provide: FEATURES, useValue: { proactiveRuns: true, projects: true, standingThreads: opts.standingThreads } },
        { provide: ProjectApiService, useValue: { get: vi.fn(), schedule: vi.fn() } },
        { provide: ScheduleApiService, useValue: { runs: vi.fn().mockReturnValue(of({ runs: [] })) } },
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: {
              paramMap: { get: (key: string) => (key === 'scheduleId' ? (opts.scheduleId ?? null) : null) },
              queryParamMap: { get: () => null },
            },
          },
        },
        {
          provide: ModelService,
          useValue: {
            availableModels: signal(MODELS),
            modelsLoading: signal(false),
            modelNameFor: (id: string) => MODELS.find((m) => m.modelId === id)?.modelName ?? null,
          },
        },
      ] as never[],
    });
    fixture = TestBed.createComponent(ScheduleFormPage);
    component = fixture.componentInstance;
    el = fixture.nativeElement;
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  }

  function fillBasics(): void {
    component.form.patchValue({ label: 'Inbox watch', promptText: 'Check my notifications', timezone: 'UTC' });
  }

  afterEach(() => TestBed.resetTestingModule());

  it('is offered for a watcher only, as a labelled checkbox, under the flag', async () => {
    await mount({ standingThreads: true });
    expect(el.querySelector('#schedule-post-to-thread')).toBeNull();
    component.form.controls.mode.setValue('watch');
    fixture.detectChanges();
    const box = el.querySelector('#schedule-post-to-thread') as HTMLInputElement;
    expect(box.type).toBe('checkbox');
    expect(box.getAttribute('aria-describedby')).toBe('schedule-post-to-thread-help');
    expect(el.querySelector('label[for="schedule-post-to-thread"]')!.textContent).toContain('Post to my thread');
  });

  it('is never offered or sent while the flag is off', async () => {
    await mount({ standingThreads: false });
    component.form.controls.mode.setValue('watch');
    fixture.detectChanges();
    expect(el.querySelector('#schedule-post-to-thread')).toBeNull();
    fillBasics();
    component.form.controls.postToThread.setValue(true);
    await component.onSubmit();
    expect(Object.keys(scheduleService.createSchedule.mock.calls[0][0])).not.toContain('postToThread');
  });

  it('is sent on a watcher’s create only when ticked, and never on a standard one', async () => {
    await mount({ standingThreads: true });
    fillBasics();
    component.form.controls.postToThread.setValue(true);
    await component.onSubmit();
    expect(Object.keys(scheduleService.createSchedule.mock.calls[0][0])).not.toContain('postToThread');

    component.form.controls.mode.setValue('watch');
    await component.onSubmit();
    expect(scheduleService.createSchedule.mock.calls[1][0].postToThread).toBe(true);
  });

  it('loads into the edit form, and an edit sends it only when it changed', async () => {
    await mount({ standingThreads: true, scheduleId: 'sched-1', loaded: stubSchedule({ postToThread: true }) });
    expect(component.form.controls.postToThread.value).toBe(true);
    await component.onSubmit();
    expect(Object.keys(scheduleService.updateSchedule.mock.calls[0][1])).not.toContain('postToThread');

    component.form.controls.postToThread.setValue(false);
    await component.onSubmit();
    expect(scheduleService.updateSchedule.mock.calls[1][1].postToThread).toBe(false);
  });
});

describe('budgetNumber', () => {
  it('reads empty as null, a pasted dollar amount as a number, and junk as NaN', () => {
    expect(budgetNumber(null)).toBeNull();
    expect(budgetNumber('')).toBeNull();
    expect(budgetNumber(0.5)).toBe(0.5);
    expect(budgetNumber('$2.50')).toBe(2.5);
    expect(budgetNumber('two')).toBeNaN();
  });
});

describe('scheduleSaveError', () => {
  it('passes the server’s own sentence through, and words the 60-minute rule', () => {
    expect(scheduleSaveError(new HttpErrorResponse({ status: 422, error: { detail: 'Nope.' } }))).toBe('Nope.');
    expect(
      scheduleSaveError(new HttpErrorResponse({ status: 422, error: { detail: 'maxCostPerDay is required for …' } })),
    ).toBe(BUDGET_REQUIRED_MESSAGE);
    expect(scheduleSaveError(new HttpErrorResponse({ status: 500 }))).toBe('Failed to save the schedule');
  });
});
