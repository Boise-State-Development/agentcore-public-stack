import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { AbstractControl, FormArray, FormControl, FormGroup, ReactiveFormsModule, ValidationErrors } from '@angular/forms';
import { FEATURES } from '../../../services/features';
import {
  NotificationChannel,
  NotificationPreferences,
  NotificationPreferencesError,
  NotificationPreferencesService,
  NotificationPreferencesUpdate,
  NotificationUrgency,
} from './notification-preferences.service';

/** 0 = Monday, the backend's convention (`datetime.weekday()`), so no mapping to JS's Sunday-first days. */
export const QUIET_DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'] as const;
const DAY_NAMES = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'] as const;

const PUSH_ROWS: readonly { urgency: NotificationUrgency; label: string; help: string }[] = [
  { urgency: 'now', label: 'Urgent', help: 'A scheduled run is waiting for your approval or answer.' },
  { urgency: 'today', label: 'Today', help: 'A watcher found something new, or a schedule needs you soon.' },
  { urgency: 'fyi', label: 'Low priority', help: 'Project changes, finished handoffs and other updates.' },
];

function browserTimezone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';
  } catch {
    return 'UTC';
  }
}

/** IANA timezone names from the runtime's own database, with the current value always present. */
function timezoneOptions(current: string): string[] {
  const intl = Intl as typeof Intl & { supportedValuesOf?: (key: string) => string[] };
  let zones: string[] = [];
  if (typeof intl.supportedValuesOf === 'function') {
    try {
      zones = intl.supportedValuesOf('timeZone');
    } catch {
      zones = [];
    }
  }
  if (!zones.length) zones = ['America/Boise', 'America/Denver', 'America/Los_Angeles', 'America/Chicago', 'America/New_York'];
  return [...new Set([...zones, 'UTC', current])].sort();
}

/** Quiet hours, when on, need two different times and at least one day. */
function quietHoursValid(group: AbstractControl): ValidationErrors | null {
  const value = group.value as { enabled: boolean; start: string; end: string; days: boolean[] };
  if (!value.enabled) return null;
  if (!value.start || !value.end) return { missingTime: true };
  if (value.start === value.end) return { sameTime: true };
  if (!value.days.some(Boolean)) return { noDays: true };
  return null;
}

/** The range the backend accepts for `dailyPushLimit` (hold-for-brief-and-daily-limit.md §4.1). */
export const DAILY_PUSH_LIMIT_MIN = 1;
export const DAILY_PUSH_LIMIT_MAX = 50;
const DEFAULT_DAILY_PUSH_LIMIT = 5;

/** A daily limit, when on, is a whole number from 1 to 50. */
function dailyLimitValid(group: AbstractControl): ValidationErrors | null {
  const value = group.value as { enabled: boolean; count: number | null };
  if (!value.enabled) return null;
  const count = value.count;
  if (count === null || !Number.isInteger(count) || count < DAILY_PUSH_LIMIT_MIN || count > DAILY_PUSH_LIMIT_MAX) {
    return { range: true };
  }
  return null;
}

/**
 * Settings → Notifications (proactive-trust §6, push-notifications P.3).
 *
 * The inbox badge card shows whenever the page does (while proactive runs or push is on). The
 * phone card (push per urgency, a daily limit on findings, quiet hours, "urgent breaks through",
 * timezone) shows only while
 * `features.pushNotifications` is on, since quiet hours only hold back pushes: nothing here is a
 * setting that visibly does nothing.
 */
@Component({
  selector: 'app-notification-settings',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [ReactiveFormsModule],
  host: { class: 'block' },
  template: `
    <div class="flex flex-col gap-8">
      <div>
        <h2 class="text-lg/7 font-semibold text-gray-900 dark:text-white">Notifications</h2>
        <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
          Choose what raises the inbox badge{{ features.pushNotifications ? ', what reaches your phone, and when to stay quiet' : '' }}.
        </p>
      </div>

      @if (loadState() === 'loading') {
        <div class="flex flex-col gap-6" aria-hidden="true">
          <div class="h-28 animate-pulse rounded-2xl bg-gray-100 motion-reduce:animate-none dark:bg-white/5"></div>
          @if (features.pushNotifications) {
            <div class="h-72 animate-pulse rounded-2xl bg-gray-100 motion-reduce:animate-none dark:bg-white/5"></div>
          }
        </div>
        <p class="sr-only" role="status">Loading notification settings</p>
      } @else if (loadState() === 'error') {
        <div role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 p-4 text-sm/6 text-state-danger-800 dark:border-state-danger-500/30 dark:bg-state-danger-900/20 dark:text-state-danger-200">
          {{ loadError() }}
          <button type="button" (click)="load()" class="ml-2 font-semibold underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500">
            Try again
          </button>
        </div>
      } @else {
        <form [formGroup]="form" (ngSubmit)="save()" class="flex flex-col gap-6" novalidate>
          <!-- Inbox badge -->
          <section aria-labelledby="badge-heading" class="rounded-2xl border border-gray-200 bg-white p-6 dark:border-white/10 dark:bg-gray-800">
            <h3 id="badge-heading" class="text-sm/6 font-medium text-gray-900 dark:text-white">Inbox badge</h3>
            <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
              Every notification is listed in the inbox. Urgent ones are listed first and always count.
            </p>
            <label class="mt-4 flex items-start gap-3 text-sm/6 text-gray-900 dark:text-white">
              <input
                type="checkbox"
                formControlName="fyiOnBadge"
                aria-describedby="fyi-badge-help"
                class="mt-1 size-4 shrink-0 rounded accent-primary-accessible dark:accent-primary-500"
              />
              <span>
                Count low-priority updates on the badge
                <span id="fyi-badge-help" class="block text-gray-600 dark:text-gray-400">
                  Project changes, finished handoffs and paused schedules.
                </span>
              </span>
            </label>
          </section>

          @if (features.pushNotifications) {
            <!-- Phone -->
            <section aria-labelledby="phone-heading" class="rounded-2xl border border-gray-200 bg-white p-6 dark:border-white/10 dark:bg-gray-800">
              <h3 id="phone-heading" class="text-sm/6 font-medium text-gray-900 dark:text-white">Phone notifications</h3>
              <p class="mt-1 text-sm/6 text-gray-600 dark:text-gray-400">
                For phones signed in to the app with notifications turned on.
              </p>

              <fieldset class="mt-4" formGroupName="push">
                <legend class="text-sm/6 font-medium text-gray-900 dark:text-white">Send to my phone</legend>
                <div class="mt-2 flex flex-col gap-3">
                  @for (row of pushRows; track row.urgency) {
                    <label class="flex items-start gap-3 text-sm/6 text-gray-900 dark:text-white">
                      <input
                        type="checkbox"
                        [formControlName]="row.urgency"
                        [attr.aria-describedby]="'push-' + row.urgency + '-help'"
                        class="mt-1 size-4 shrink-0 rounded accent-primary-accessible dark:accent-primary-500"
                      />
                      <span>
                        {{ row.label }}
                        <span [id]="'push-' + row.urgency + '-help'" class="block text-gray-600 dark:text-gray-400">{{ row.help }}</span>
                      </span>
                    </label>
                  }
                </div>
              </fieldset>

              <fieldset class="mt-6 border-t border-gray-200 pt-6 dark:border-white/10" formGroupName="limit">
                <legend class="sr-only">Daily limit</legend>
                <label class="flex items-start gap-3 text-sm/6 font-medium text-gray-900 dark:text-white">
                  <input
                    type="checkbox"
                    id="limit-enabled"
                    formControlName="enabled"
                    aria-describedby="limit-help"
                    class="mt-1 size-4 shrink-0 rounded accent-primary-accessible dark:accent-primary-500"
                  />
                  <span>
                    Daily limit
                    <span id="limit-help" class="block font-normal text-gray-600 dark:text-gray-400">
                      Past the limit, findings wait in the inbox and on the badge, and aren't sent later. Urgent items and runs
                      waiting for your answer always come through and don't count.
                    </span>
                  </span>
                </label>

                @if (limitEnabled()) {
                  <div class="mt-4 pl-7">
                    <label for="daily-limit" class="flex flex-wrap items-center gap-2 text-sm/6 text-gray-900 dark:text-white">
                      <span>Notify me about at most</span>
                      <input
                        id="daily-limit"
                        type="number"
                        inputmode="numeric"
                        [min]="limitMin"
                        [max]="limitMax"
                        step="1"
                        formControlName="count"
                        [attr.aria-invalid]="limitError() ? 'true' : null"
                        [attr.aria-describedby]="limitError() ? 'limit-error' : null"
                        class="block w-20 rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                      />
                      <span>findings a day</span>
                    </label>
                    @if (limitError(); as error) {
                      <p id="limit-error" class="mt-2 text-sm/6 text-state-danger-700 dark:text-state-danger-300">{{ error }}</p>
                    }
                  </div>
                }
              </fieldset>

              <fieldset class="mt-6 border-t border-gray-200 pt-6 dark:border-white/10" formGroupName="quiet">
                <legend class="sr-only">Quiet hours</legend>
                <label class="flex items-start gap-3 text-sm/6 font-medium text-gray-900 dark:text-white">
                  <input
                    type="checkbox"
                    id="quiet-enabled"
                    formControlName="enabled"
                    aria-describedby="quiet-help"
                    class="mt-1 size-4 shrink-0 rounded accent-primary-accessible dark:accent-primary-500"
                  />
                  <span>
                    Quiet hours
                    <span id="quiet-help" class="block font-normal text-gray-600 dark:text-gray-400">
                      Hold back phone notifications during these hours. What arrives then waits in the inbox and on the badge;
                      it isn't sent later.
                    </span>
                  </span>
                </label>

                @if (quietEnabled()) {
                  <div class="mt-4 flex flex-col gap-4 pl-7">
                    <div class="flex flex-wrap gap-4">
                      <div>
                        <label for="quiet-start" class="block text-sm/6 text-gray-900 dark:text-white">From</label>
                        <input
                          id="quiet-start"
                          type="time"
                          formControlName="start"
                          [attr.aria-invalid]="quietError() ? 'true' : null"
                          [attr.aria-describedby]="quietError() ? 'quiet-error' : null"
                          class="mt-1 block rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:[color-scheme:dark]"
                        />
                      </div>
                      <div>
                        <label for="quiet-end" class="block text-sm/6 text-gray-900 dark:text-white">Until</label>
                        <input
                          id="quiet-end"
                          type="time"
                          formControlName="end"
                          [attr.aria-invalid]="quietError() ? 'true' : null"
                          [attr.aria-describedby]="quietError() ? 'quiet-error' : null"
                          class="mt-1 block rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white dark:[color-scheme:dark]"
                        />
                      </div>
                    </div>

                    <fieldset>
                      <legend class="text-sm/6 text-gray-900 dark:text-white">Starting on</legend>
                      <div class="mt-1 flex flex-wrap gap-2" formArrayName="days">
                        @for (day of days; track day; let i = $index) {
                          <label class="flex items-center gap-1.5 rounded-2xl border border-gray-300 px-2.5 py-1 text-sm/6 text-gray-900 has-[:checked]:border-primary-500 has-[:checked]:bg-primary-50 dark:border-gray-600 dark:text-white dark:has-[:checked]:bg-primary-500/10">
                            <input
                              type="checkbox"
                              [formControlName]="i"
                              [attr.aria-label]="dayNames[i]"
                              class="size-3.5 rounded accent-primary-accessible dark:accent-primary-500"
                            />
                            <span aria-hidden="true">{{ day }}</span>
                          </label>
                        }
                      </div>
                    </fieldset>

                    @if (quietError(); as error) {
                      <p id="quiet-error" class="text-sm/6 text-state-danger-700 dark:text-state-danger-300">{{ error }}</p>
                    }

                    <label class="flex items-start gap-3 text-sm/6 text-gray-900 dark:text-white">
                      <input
                        type="checkbox"
                        formControlName="nowBreaksThrough"
                        aria-describedby="breaks-through-help"
                        class="mt-1 size-4 shrink-0 rounded accent-primary-accessible dark:accent-primary-500"
                      />
                      <span>
                        Urgent items break through
                        <span id="breaks-through-help" class="block text-gray-600 dark:text-gray-400">
                          A run waiting for your approval still notifies you during quiet hours.
                        </span>
                      </span>
                    </label>

                    <div>
                      <label for="quiet-timezone" class="block text-sm/6 text-gray-900 dark:text-white">Time zone</label>
                      <select
                        id="quiet-timezone"
                        formControlName="timezone"
                        class="mt-1 block w-full max-w-sm rounded-2xl border border-gray-300 bg-white px-3 py-2 text-sm/6 text-gray-900 focus:border-primary-500 focus:outline-none focus:ring-2 focus:ring-primary-500 dark:border-gray-600 dark:bg-gray-900 dark:text-white"
                      >
                        @for (zone of timezones(); track zone) {
                          <option [value]="zone">{{ zone }}</option>
                        }
                      </select>
                    </div>
                  </div>
                }
              </fieldset>
            </section>
          }

          <div class="flex flex-wrap items-center gap-3">
            <button
              type="submit"
              [disabled]="saving()"
              class="rounded-2xl bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white shadow-xs hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {{ saving() ? 'Saving…' : 'Save' }}
            </button>
            <p role="status" class="text-sm/6 text-gray-600 dark:text-gray-400">{{ savedMessage() }}</p>
          </div>
          @if (saveError(); as error) {
            <div role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 p-4 text-sm/6 text-state-danger-800 dark:border-state-danger-500/30 dark:bg-state-danger-900/20 dark:text-state-danger-200">
              {{ error.message }}
              @if (error.code === 'conflict') {
                <button type="button" (click)="load()" class="ml-2 font-semibold underline underline-offset-2 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500">
                  Reload
                </button>
              }
            </div>
          }
        </form>
      }
    </div>
  `,
})
export class NotificationSettingsPage implements OnInit {
  protected readonly features = inject(FEATURES);
  private service = inject(NotificationPreferencesService);

  protected readonly pushRows = PUSH_ROWS;
  protected readonly days = QUIET_DAYS;
  protected readonly dayNames = DAY_NAMES;
  protected readonly limitMin = DAILY_PUSH_LIMIT_MIN;
  protected readonly limitMax = DAILY_PUSH_LIMIT_MAX;

  protected readonly loadState = signal<'loading' | 'ready' | 'error'>('loading');
  protected readonly loadError = signal('');
  protected readonly saving = signal(false);
  protected readonly saveError = signal<NotificationPreferencesError | null>(null);
  protected readonly savedMessage = signal('');
  private readonly version = signal(0);
  private readonly quietState = signal<{ enabled: boolean; error: string }>({ enabled: false, error: '' });
  private readonly limitState = signal<{ enabled: boolean; error: string }>({ enabled: false, error: '' });
  private readonly timezone = signal('UTC');

  protected readonly quietEnabled = computed(() => this.quietState().enabled);
  protected readonly quietError = computed(() => this.quietState().error);
  protected readonly limitEnabled = computed(() => this.limitState().enabled);
  protected readonly limitError = computed(() => this.limitState().error);
  protected readonly timezones = computed(() => timezoneOptions(this.timezone()));

  readonly form = new FormGroup({
    fyiOnBadge: new FormControl(true, { nonNullable: true }),
    push: new FormGroup({
      now: new FormControl(true, { nonNullable: true }),
      today: new FormControl(true, { nonNullable: true }),
      fyi: new FormControl(false, { nonNullable: true }),
    }),
    limit: new FormGroup(
      {
        enabled: new FormControl(false, { nonNullable: true }),
        count: new FormControl<number | null>(DEFAULT_DAILY_PUSH_LIMIT),
      },
      { validators: dailyLimitValid },
    ),
    quiet: new FormGroup(
      {
        enabled: new FormControl(false, { nonNullable: true }),
        start: new FormControl('21:00', { nonNullable: true }),
        end: new FormControl('07:00', { nonNullable: true }),
        days: new FormArray(QUIET_DAYS.map(() => new FormControl(true, { nonNullable: true }))),
        nowBreaksThrough: new FormControl(true, { nonNullable: true }),
        timezone: new FormControl('UTC', { nonNullable: true }),
      },
      { validators: quietHoursValid },
    ),
  });

  constructor() {
    const quiet = this.form.controls.quiet;
    quiet.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.syncQuietState());
    this.form.controls.limit.valueChanges.pipe(takeUntilDestroyed()).subscribe(() => this.syncLimitState());
  }

  ngOnInit(): void {
    void this.load();
  }

  async load(): Promise<void> {
    this.loadState.set('loading');
    this.saveError.set(null);
    this.savedMessage.set('');
    try {
      this.apply(await this.service.load());
      this.loadState.set('ready');
    } catch (error) {
      this.loadError.set(error instanceof NotificationPreferencesError ? error.message : 'Couldn’t load your notification settings.');
      this.loadState.set('error');
    }
  }

  async save(): Promise<void> {
    if (this.saving()) return;
    this.form.markAllAsTouched();
    this.syncQuietState(true);
    this.syncLimitState(true);
    if (this.form.invalid) return;
    this.saving.set(true);
    this.saveError.set(null);
    this.savedMessage.set('');
    try {
      this.apply(await this.service.save(this.toUpdate()));
      this.savedMessage.set('Saved.');
    } catch (error) {
      this.saveError.set(
        error instanceof NotificationPreferencesError
          ? error
          : new NotificationPreferencesError('unavailable', 'Couldn’t save. Try again.'),
      );
    } finally {
      this.saving.set(false);
    }
  }

  private apply(prefs: NotificationPreferences): void {
    const timezone = prefs.version === 0 ? browserTimezone() : prefs.timezone;
    const days = prefs.quietHours?.days;
    const limit = prefs.dailyPushLimit ?? null;
    this.version.set(prefs.version);
    this.timezone.set(timezone);
    this.form.setValue({
      fyiOnBadge: prefs.channels.fyi.includes('bell'),
      push: {
        now: prefs.channels.now.includes('push'),
        today: prefs.channels.today.includes('push'),
        fyi: prefs.channels.fyi.includes('push'),
      },
      limit: { enabled: limit !== null, count: limit ?? DEFAULT_DAILY_PUSH_LIMIT },
      quiet: {
        enabled: prefs.quietHours !== null,
        start: prefs.quietHours?.start ?? '21:00',
        end: prefs.quietHours?.end ?? '07:00',
        days: QUIET_DAYS.map((_, i) => (days ? days.includes(i) : true)),
        nowBreaksThrough: prefs.nowBreaksThrough,
        timezone,
      },
    });
    this.form.markAsPristine();
    this.syncQuietState();
    this.syncLimitState();
  }

  private toUpdate(): NotificationPreferencesUpdate {
    const value = this.form.getRawValue();
    const channels = (urgency: NotificationUrgency, bell: boolean): NotificationChannel[] => {
      const list: NotificationChannel[] = bell ? ['bell'] : [];
      if (value.push[urgency]) list.push('push');
      return list;
    };
    const picked = value.quiet.days.map((on, i) => (on ? i : -1)).filter(i => i >= 0);
    return {
      timezone: value.quiet.timezone,
      quietHours: value.quiet.enabled
        ? { start: value.quiet.start, end: value.quiet.end, days: picked.length === QUIET_DAYS.length ? null : picked }
        : null,
      nowBreaksThrough: value.quiet.nowBreaksThrough,
      dailyPushLimit: value.limit.enabled ? value.limit.count : null,
      channels: {
        now: channels('now', true),
        today: channels('today', true),
        fyi: channels('fyi', value.fyiOnBadge),
      },
      version: this.version(),
    };
  }

  /** Mirror the daily-limit group into signals, as the quiet-hours one is. */
  private syncLimitState(showErrors = false): void {
    const limit = this.form.controls.limit;
    const shown = showErrors || limit.touched;
    const error = shown && limit.errors?.['range'] ? `Enter a whole number from ${DAILY_PUSH_LIMIT_MIN} to ${DAILY_PUSH_LIMIT_MAX}.` : '';
    this.limitState.set({ enabled: limit.controls.enabled.value, error });
  }

  /** Mirror the quiet-hours group into signals, so the OnPush template reacts without reading the form. */
  private syncQuietState(showErrors = false): void {
    const quiet = this.form.controls.quiet;
    const errors = quiet.errors ?? {};
    const shown = showErrors || quiet.touched;
    let error = '';
    if (shown && errors['missingTime']) error = 'Choose a start and an end time.';
    else if (shown && errors['sameTime']) error = 'The start and end times must differ.';
    else if (shown && errors['noDays']) error = 'Choose at least one day.';
    this.quietState.set({ enabled: quiet.controls.enabled.value, error });
  }
}
