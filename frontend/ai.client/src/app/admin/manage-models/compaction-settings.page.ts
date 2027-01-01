import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';
import { DatePipe, DecimalPipe, NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { NgIcon, provideIcons } from '@ng-icons/core';
import { heroChevronRight, heroExclamationTriangle } from '@ng-icons/heroicons/outline';
import { SpinnerComponent } from '../../components/spinner/spinner.component';
import { ModelsTabsComponent } from './components/models-tabs.component';
import {
  COMPACTION_LEVELS,
  CompactionLevel,
  CompactionLevelOverride,
  CompactionSettings,
  CompactionSettingsUpdate,
  CompactionSharedOverride,
} from './models/compaction-settings.model';
import { CompactionSettingsService } from './services/compaction-settings.service';

const LEVEL_COPY: Record<CompactionLevel, { label: string; description: string }> = {
  sooner: { label: 'Sooner', description: 'Summarizes earlier. Usually costs less, most of all when people come back after a break.' },
  standard: { label: 'Standard', description: "This deployment's own numbers." },
  later: {
    label: 'Later',
    description: 'Keeps more of the conversation word for word. Can cost much more per message after a break.',
  },
};

/** One advanced number. `scale` is what the field shows per stored unit: 100 for a ratio shown as a percentage. */
interface NumberField<K extends string> {
  key: K;
  label: string;
  help: string;
  unit: string;
  scale: number;
  min: number;
  max: number;
  step: number;
}

type LevelKey = keyof CompactionLevelOverride;
type SharedKey = keyof CompactionSharedOverride;

const LEVEL_FIELDS: NumberField<LevelKey>[] = [
  { key: 'ceilingRatio', label: "Share of the model's context window", help: '', unit: '%', scale: 100, min: 10, max: 65, step: 1 },
  { key: 'ceilingCapTokens', label: 'Never more than', help: '', unit: 'tokens', scale: 1, min: 20_000, max: 500_000, step: 1_000 },
];

const SHARED_FIELDS: NumberField<SharedKey>[] = [
  { key: 'floorRatio', label: 'Recent history to keep', help: 'As a share of the trigger. The rest is summarized.', unit: '%', scale: 100, min: 10, max: 60, step: 1 },
  { key: 'protectedTurns', label: 'Latest turns to protect', help: 'Kept word for word whenever they fit.', unit: 'turns', scale: 1, min: 1, max: 10, step: 1 },
  { key: 'hardCeilingMultiplier', label: 'Latest point to apply a summary', help: 'As a multiple of the trigger. Until then it waits for the prompt cache to expire.', unit: '×', scale: 1, min: 1.1, max: 3, step: 0.1 },
  { key: 'hardCeilingRatio', label: 'Limit on that point', help: "As a share of the model's context window.", unit: '%', scale: 100, min: 11, max: 90, step: 1 },
];

/** Shown beside the long-context switch, and kept with the advanced numbers. */
const LONG_CONTEXT_CAP: NumberField<'ceilingCapTokens'> = {
  key: 'ceilingCapTokens', label: 'Summarize these conversations at', help: 'Sooner on a model whose long-context window is smaller.', unit: 'tokens', scale: 1, min: 100_000, max: 500_000, step: 10_000,
};
const LONG_CONTEXT_CAP_ID = `longContext.${LONG_CONTEXT_CAP.key}`;

/** The advanced fields as typed, keyed `sooner.ceilingRatio` or `shared.floorRatio`. Empty: the deployment's own. */
type NumberDraft = Record<string, string>;

/** Round away float noise: 0.29 * 100 is 28.999999999999996. */
const clean = (value: number): number => Number(value.toFixed(6));

/**
 * The Compaction tab: how soon conversations are summarized, whether users may choose, and the
 * numbers behind each level. docs/specs/compaction-threshold-settings.md §3.2, §3.10.
 */
@Component({
  selector: 'app-compaction-settings-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DatePipe, DecimalPipe, NgTemplateOutlet, NgIcon, SpinnerComponent, ModelsTabsComponent],
  providers: [provideIcons({ heroChevronRight, heroExclamationTriangle })],
  templateUrl: './compaction-settings.page.html',
})
export class CompactionSettingsPage {
  private readonly service = inject(CompactionSettingsService);

  protected readonly resource = this.service.settingsResource;
  protected readonly data = computed(() =>
    this.resource.hasValue() ? this.resource.value() : undefined,
  );

  protected readonly levels = COMPACTION_LEVELS;
  protected readonly copy = LEVEL_COPY;
  protected readonly levelFields = LEVEL_FIELDS;
  protected readonly sharedFields = SHARED_FIELDS;
  protected readonly longContextCap = LONG_CONTEXT_CAP;
  protected readonly longContextCapId = LONG_CONTEXT_CAP_ID;

  protected readonly defaultLevel = signal<CompactionLevel>('standard');
  protected readonly userChoice = signal(true);
  protected readonly allowed = signal<ReadonlySet<CompactionLevel>>(new Set(COMPACTION_LEVELS));
  protected readonly longContext = signal(false);
  protected readonly numbers = signal<NumberDraft>({});
  protected readonly advancedOpen = signal(false);

  protected readonly saving = signal(false);
  protected readonly savedNotice = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly conflict = signal(false);

  constructor() {
    // Reset the draft whenever the stored settings change (first load, a save, a reload).
    effect(() => {
      const data = this.data();
      if (data) {
        this.load(data.settings);
      }
    });
  }

  /** Every advanced field with its draft key, for validation. */
  private readonly allFields: { id: string; field: NumberField<string> }[] = [
    ...COMPACTION_LEVELS.flatMap(level =>
      LEVEL_FIELDS.map(field => ({ id: `${level}.${field.key}`, field })),
    ),
    ...SHARED_FIELDS.map(field => ({ id: `shared.${field.key}`, field })),
    { id: LONG_CONTEXT_CAP_ID, field: LONG_CONTEXT_CAP },
  ];

  protected readonly fieldErrors = computed<Record<string, string>>(() => {
    const draft = this.numbers();
    const errors: Record<string, string> = {};
    for (const { id, field } of this.allFields) {
      const text = (draft[id] ?? '').trim();
      if (!text) {
        continue;
      }
      const value = Number(text);
      const whole = field.key === 'ceilingCapTokens' || field.key === 'protectedTurns';
      if (!Number.isFinite(value) || value < field.min || value > field.max) {
        errors[id] = `Enter ${field.min.toLocaleString('en-US')} to ${field.max.toLocaleString('en-US')}.`;
      } else if (whole && !Number.isInteger(value)) {
        errors[id] = 'Enter a whole number.';
      }
    }
    return errors;
  });

  protected readonly invalid = computed(() => Object.keys(this.fieldErrors()).length > 0);

  protected readonly draft = computed<CompactionSettingsUpdate>(() => {
    const draft = this.numbers();
    const read = <K extends string>(prefix: string, fields: NumberField<K>[]) => {
      const out: Partial<Record<K, number>> = {};
      for (const field of fields) {
        const text = (draft[`${prefix}.${field.key}`] ?? '').trim();
        if (text) {
          out[field.key] = clean(Number(text) / field.scale);
        }
      }
      return out;
    };
    const levels: CompactionSettingsUpdate['levels'] = {};
    for (const level of COMPACTION_LEVELS) {
      const numbers = read(level, LEVEL_FIELDS);
      if (Object.keys(numbers).length > 0) {
        levels[level] = numbers;
      }
    }
    return {
      defaultLevel: this.defaultLevel(),
      userChoiceEnabled: this.userChoice(),
      allowedLevels: COMPACTION_LEVELS.filter(level => this.allowed().has(level)),
      levels,
      shared: read('shared', SHARED_FIELDS),
      longContext: {
        userOptInEnabled: this.longContext(),
        ceilingCapTokens: read('longContext', [LONG_CONTEXT_CAP]).ceilingCapTokens ?? null,
      },
      version: this.data()?.settings.version ?? 0,
    };
  });

  protected readonly dirty = computed(() => {
    const stored = this.data()?.settings;
    if (!stored) {
      return false;
    }
    const draft = this.draft();
    return (
      draft.defaultLevel !== stored.defaultLevel ||
      draft.userChoiceEnabled !== stored.userChoiceEnabled ||
      draft.longContext.userOptInEnabled !== stored.longContext.userOptInEnabled ||
      draft.allowedLevels.join() !== stored.allowedLevels.join() ||
      JSON.stringify(this.numbers()) !== JSON.stringify(this.numbersOf(stored))
    );
  });

  /** Whether any advanced number is stored, so there is something to reset. */
  protected readonly hasOverrides = computed(() => {
    const stored = this.data()?.settings;
    return (
      !!stored &&
      Object.entries(this.numbersOf(stored)).some(([id, value]) => id !== LONG_CONTEXT_CAP_ID && value !== '')
    );
  });

  /**
   * What an empty field means. The number in force is the deployment's own only while the admin
   * has not stored one for that field.
   */
  protected placeholder(id: string): string {
    const data = this.data();
    if (!data || this.numbersOf(data.settings)[id]) {
      return 'Default';
    }
    if (id === LONG_CONTEXT_CAP_ID) {
      return String(data.longContextCapTokens);
    }
    const [group, key] = id.split('.');
    if (group === 'shared') {
      const field = SHARED_FIELDS.find(f => f.key === key)!;
      return String(clean(data.sharedValues[field.key] * field.scale));
    }
    const field = LEVEL_FIELDS.find(f => f.key === key)!;
    return String(clean(data.levelValues[group as CompactionLevel][field.key] * field.scale));
  }

  protected selectDefault(level: CompactionLevel): void {
    this.defaultLevel.set(level);
    // The levels users may pick always include the default.
    this.allowed.update(allowed => new Set([...allowed, level]));
    this.touched();
  }

  protected toggleUserChoice(): void {
    this.userChoice.update(on => !on);
    this.touched();
  }

  protected toggleAllowed(level: CompactionLevel): void {
    if (level === this.defaultLevel()) {
      return;
    }
    this.allowed.update(allowed => {
      const next = new Set(allowed);
      if (!next.delete(level)) {
        next.add(level);
      }
      return next;
    });
    this.touched();
  }

  protected toggleLongContext(): void {
    this.longContext.update(on => !on);
    // The number is hidden while the switch is off, so an unsaved one can't block Save unseen.
    const stored = this.data()?.settings;
    if (!this.longContext() && stored) {
      this.numbers.update(numbers => ({
        ...numbers,
        [LONG_CONTEXT_CAP_ID]: this.numbersOf(stored)[LONG_CONTEXT_CAP_ID],
      }));
    }
    this.touched();
  }

  /** Models a user could turn it on for, by the last saved settings. */
  protected readonly longContextModels = computed(() =>
    (this.data()?.models ?? []).filter(model => model.longContext?.passesLine).map(model => model.modelName),
  );

  protected setNumber(id: string, event: Event): void {
    const value = (event.target as HTMLInputElement).value;
    this.numbers.update(numbers => ({ ...numbers, [id]: value }));
    this.touched();
  }

  protected discard(): void {
    const stored = this.data()?.settings;
    if (stored) {
      this.load(stored);
    }
    this.error.set(null);
  }

  protected reload(): void {
    this.conflict.set(false);
    this.error.set(null);
    this.resource.reload();
  }

  protected async save(): Promise<void> {
    if (this.saving() || !this.dirty() || this.invalid()) {
      return;
    }
    await this.write(() => this.service.update(this.draft()));
  }

  protected async resetNumbers(): Promise<void> {
    const version = this.data()?.settings.version;
    if (this.saving() || !version) {
      return;
    }
    await this.write(() => this.service.resetOverrides(version));
  }

  private async write(send: () => Promise<void>): Promise<void> {
    this.saving.set(true);
    this.error.set(null);
    this.conflict.set(false);
    this.savedNotice.set(false);
    try {
      await send();
      this.savedNotice.set(true);
    } catch (err) {
      const http = err instanceof HttpErrorResponse ? err : null;
      this.conflict.set(http?.status === 409);
      const detail = http?.error?.detail;
      this.error.set(typeof detail === 'string' ? detail : 'Could not save. Please try again.');
    } finally {
      this.saving.set(false);
    }
  }

  private touched(): void {
    this.savedNotice.set(false);
    this.error.set(null);
  }

  private load(settings: CompactionSettings): void {
    this.defaultLevel.set(settings.defaultLevel);
    this.userChoice.set(settings.userChoiceEnabled);
    this.allowed.set(new Set(settings.allowedLevels));
    this.longContext.set(settings.longContext.userOptInEnabled);
    this.numbers.set(this.numbersOf(settings));
  }

  /** The stored numbers as the fields show them. Every field has a key, so two drafts compare. */
  private numbersOf(settings: CompactionSettings): NumberDraft {
    const show = (value: number | null | undefined, scale: number) =>
      value === null || value === undefined ? '' : String(clean(value * scale));
    const draft: NumberDraft = {};
    for (const level of COMPACTION_LEVELS) {
      for (const field of LEVEL_FIELDS) {
        draft[`${level}.${field.key}`] = show(settings.levels[level]?.[field.key], field.scale);
      }
    }
    for (const field of SHARED_FIELDS) {
      draft[`shared.${field.key}`] = show(settings.shared[field.key], field.scale);
    }
    draft[LONG_CONTEXT_CAP_ID] = show(settings.longContext.ceilingCapTokens, LONG_CONTEXT_CAP.scale);
    return draft;
  }
}
