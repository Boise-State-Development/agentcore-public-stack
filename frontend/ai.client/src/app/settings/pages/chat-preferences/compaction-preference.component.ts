import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { CompactionLevel } from '../../../admin/manage-models/models/compaction-settings.model';
import { SpinnerComponent } from '../../../components/spinner/spinner.component';
import { CompactionPreferences, CompactionPreferencesService } from './compaction-preferences.service';

/** No cost claim on `sooner`: on a small-window model it can cost more (spec §6.1). */
const COPY: Record<CompactionLevel, { label: string; description: string }> = {
  sooner: { label: 'Sooner', description: 'Summarizes earlier, so replies work from a shorter conversation.' },
  standard: { label: 'Standard', description: 'A balance that suits most conversations.' },
  later: { label: 'Later', description: 'Keeps more word for word. Can cost more per message.' },
};

/** Settings → Chat preferences: when a long conversation's earlier messages are summarized. */
@Component({
  selector: 'app-compaction-preference',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [SpinnerComponent],
  host: { class: 'block' },
  template: `
    @if (!hidden()) {
      <div class="rounded-lg border border-gray-200 bg-white p-6 dark:border-white/10 dark:bg-gray-800">
        <h3 id="compaction-heading" class="text-sm/6 font-medium text-gray-900 dark:text-white">
          When to summarize earlier messages
        </h3>
        <p id="compaction-help" class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
          When a conversation gets long, the assistant works from a summary of its earlier messages. You can still
          read all of them.
        </p>

        @if (prefs(); as data) {
          @if (!data.levelsApply) {
            <p class="mt-3 text-sm/6 text-gray-700 dark:text-gray-300">This can't be changed here.</p>
          } @else if (!canChoose()) {
            <p class="mt-3 text-sm/6 text-gray-700 dark:text-gray-300">
              Set by your organization: <span class="font-medium text-gray-900 dark:text-white">{{ copy[data.level].label }}</span>
            </p>
          } @else {
            <div
              class="mt-4 grid gap-3 sm:grid-cols-3"
              role="radiogroup"
              aria-labelledby="compaction-heading"
              aria-describedby="compaction-help"
            >
              @for (level of data.allowedLevels; track level) {
                <label
                  class="flex cursor-pointer gap-3 rounded-2xl border border-gray-300 p-3 has-checked:border-primary-500 has-checked:ring-1 has-checked:ring-primary-500 has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-primary-500 dark:border-gray-600"
                >
                  <input
                    type="radio"
                    name="compaction-level"
                    [value]="level"
                    [checked]="shown() === level"
                    (change)="pick(level)"
                    class="mt-1 size-4 shrink-0 accent-primary-500 focus:outline-none"
                  />
                  <span class="min-w-0">
                    <span class="block text-sm/6 font-medium text-gray-900 dark:text-white">{{ copy[level].label }}{{ level === data.defaultLevel ? ' (default)' : '' }}</span>
                    <span class="block text-sm/6 text-gray-600 dark:text-gray-400">{{ copy[level].description }}</span>
                  </span>
                </label>
              }
            </div>
          }
          @if (overruled(); as saved) {
            <p class="mt-3 text-sm/6 text-gray-700 dark:text-gray-300">
              You picked {{ copy[saved].label }}, which your organization doesn't offer right now.
            </p>
          }
          @if (preview(); as line) {
            <p class="mt-3 text-sm/6 text-gray-700 dark:text-gray-300" data-testid="compaction-preview">{{ line }}</p>
          }
          @if (canChoose()) {
            <p class="mt-1 text-xs/5 text-gray-600 dark:text-gray-400">
              Applies to all your conversations within about a minute. Scheduled runs use your organization's default.
            </p>
          }
        } @else if (!error()) {
          <div class="mt-3 flex items-center gap-2 text-sm/6 text-gray-600 dark:text-gray-400">
            <app-spinner size="sm" label="Loading" /> Loading...
          </div>
        }

        <p role="status" class="text-xs/5" [class]="status() ? 'mt-2 text-state-success-700 dark:text-state-success-400' : ''">{{ status() }}</p>
        @if (error(); as message) {
          <p role="alert" class="mt-2 text-sm/6 text-state-danger-600 dark:text-state-danger-400">
            {{ message }}
            @if (!prefs()) {
              <button
                type="button"
                (click)="load()"
                class="rounded-sm font-medium underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500"
              >Try again</button>
            }
          </p>
        }
      </div>
    }
  `,
})
export class CompactionPreferenceComponent {
  private readonly service = inject(CompactionPreferencesService);

  /** The model the preview line is about: the user's default. */
  readonly modelId = input<string | null>(null);

  protected readonly copy = COPY;
  protected readonly prefs = signal<CompactionPreferences | null>(null);
  protected readonly error = signal<string | null>(null);
  protected readonly status = signal('');
  /** The server has the feature off. The SPA's flag drifted, so there is nothing to show. */
  protected readonly hidden = signal(false);
  /** Picked and not yet saved. Kept apart from `prefs` so a refused save shows the old choice again. */
  private readonly pending = signal<CompactionLevel | null>(null);
  private saving = false;

  protected readonly shown = computed(() => this.pending() ?? this.prefs()?.level);
  protected readonly canChoose = computed(() => {
    const prefs = this.prefs();
    return !!prefs && prefs.levelsApply && prefs.userChoiceEnabled && prefs.allowedLevels.length > 1;
  });
  /** The saved level while another one runs in its place. */
  protected readonly overruled = computed(() => {
    const prefs = this.prefs();
    return prefs?.levelsApply && prefs.savedLevel && prefs.savedLevel !== prefs.level ? prefs.savedLevel : null;
  });
  protected readonly preview = computed(() => {
    const prefs = this.prefs();
    const level = this.shown();
    const model = prefs?.models.find((m) => m.modelId === this.modelId());
    if (!prefs?.levelsApply || !level || !model) return null;
    return `On ${model.modelName}: summarizes after about ${Math.round(model.levels[level].ceiling / 1000)}K tokens.`;
  });

  constructor() {
    void this.load();
  }

  protected async load(): Promise<void> {
    this.error.set(null);
    try {
      this.prefs.set(await this.service.load());
    } catch (err) {
      if (err instanceof HttpErrorResponse && err.status === 404) {
        this.hidden.set(true);
        return;
      }
      this.error.set('Couldn’t load this setting.');
    }
  }

  /** Saves at once. Arrow keys move through the levels quickly, so only the last pick has to land. */
  protected async pick(level: CompactionLevel): Promise<void> {
    this.pending.set(level);
    this.status.set('');
    this.error.set(null);
    if (this.saving) return;
    this.saving = true;
    try {
      for (let next = this.pending(); next; next = this.pending()) {
        this.prefs.set(await this.service.save(next, this.prefs()?.version ?? 0));
        if (this.pending() === next) this.pending.set(null);
      }
      this.status.set('Saved');
    } catch (err) {
      this.pending.set(null);
      const http = err instanceof HttpErrorResponse ? err : null;
      if (http?.status === 409 || http?.status === 403) {
        await this.load();
        this.error.set(
          http.status === 409
            ? 'This setting changed in another window, so your pick wasn’t saved. Here is the latest.'
            : 'Your organization changed what you can pick, so your choice wasn’t saved.',
        );
      } else {
        this.error.set('Couldn’t save. Please try again.');
      }
    } finally {
      this.saving = false;
    }
  }
}
