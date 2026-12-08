import { ChangeDetectionStrategy, Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { ConnectorStatusService } from '../settings/connectors/services/connector-status.service';
import { UserConnectorsService } from '../settings/connectors/services/user-connectors.service';
import { OAuthConsentService } from '../services/oauth-consent/oauth-consent.service';
import { ThreadsService } from '../threads/threads.service';
import { AssistantSourcesPickerComponent } from './components/assistant-sources-picker.component';
import {
  ABOUT_USER_MAX,
  AssistantState,
  SourceOption,
  browserTimezone,
  cadenceLabel,
  defaultBriefHour,
  hourLabel,
  initialPicks,
  selectedRefs,
} from './personal-assistant.models';
import { PersonalAssistantService } from './personal-assistant.service';

type Step = 'about' | 'sources' | 'brief' | 'signins';

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

/**
 * Setting up the user's assistant from the blueprint they are offered (docs/specs/personal-assistants.md
 * §4.4, §8): the offer's name and pitch, the `aboutPrompt` question, Sources, the brief's hour in the
 * browser's time zone, then `POST /assistant`, and a last screen that walks through the sign-ins the
 * chosen sources need. Nothing is written until Set up.
 */
@Component({
  selector: 'app-assistant-setup-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, RouterLink, AssistantSourcesPickerComponent],
  host: { class: 'block' },
  template: `
    <div class="mx-auto max-w-2xl px-4 py-8 sm:px-6">
      @if (loading()) {
        <div class="animate-pulse motion-reduce:animate-none" aria-hidden="true">
          <div class="h-8 w-2/3 rounded-sm bg-gray-200 dark:bg-white/10"></div>
          <div class="mt-3 h-4 w-full rounded-sm bg-gray-200 dark:bg-white/10"></div>
          <div class="mt-8 h-32 rounded-2xl bg-gray-200 dark:bg-white/10"></div>
        </div>
        <p class="sr-only" role="status">Loading your assistant</p>
      } @else if (loadError()) {
        <p role="alert" class="rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-900 dark:bg-state-danger-900/20 dark:text-state-danger-300">
          {{ loadError() }}
        </p>
      } @else if (step() === 'signins' && done(); as result) {
        <h1 class="text-2xl/8 font-semibold text-gray-900 dark:text-white">{{ result.assistant?.emoji }} {{ result.assistant?.name }} is ready</h1>
        @if (signIns().length) {
          <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">
            Sign in to these so your assistant can read them. You can do this later from Settings → Assistant.
          </p>
          <ul role="list" class="mt-5 divide-y divide-gray-100 rounded-2xl border border-gray-200 bg-white dark:divide-white/5 dark:border-white/10 dark:bg-gray-900">
            @for (provider of signIns(); track provider) {
              <li class="flex items-center justify-between gap-3 px-4 py-3">
                <span class="text-sm/6 font-medium text-gray-900 dark:text-white">{{ connectors.displayNameFor(provider) }}</span>
                @if (status.stateFor(provider) === 'connected') {
                  <span class="text-sm/6 font-medium text-state-success-700 dark:text-state-success-300">Signed in</span>
                } @else {
                  <button
                    type="button"
                    (click)="signIn(provider)"
                    class="rounded-full border border-gray-300 bg-white px-3 py-1.5 text-sm/6 font-semibold text-gray-900 hover:bg-gray-50 dark:border-gray-600 dark:bg-gray-800 dark:text-white dark:hover:bg-gray-700"
                  >
                    Sign in
                  </button>
                }
              </li>
            }
          </ul>
        } @else {
          <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">Nothing to sign in to.</p>
        }
        @if (result.scheduledRunsEnabled === false) {
          <p class="mt-5 rounded-2xl border border-state-warning-200 bg-state-warning-50 px-4 py-3 text-sm/6 text-state-warning-800 dark:border-state-warning-900 dark:bg-state-warning-900/20 dark:text-state-warning-200">
            Your brief and check-ins are set up, but scheduled runs aren’t on yet.
            <a routerLink="/schedules" class="font-semibold underline">Turn them on</a> so they can run while you’re away.
          </p>
        }
        <div class="mt-8 flex justify-end gap-3">
          <a routerLink="/settings/assistant" class="rounded-full px-4 py-2 text-sm/6 font-semibold text-gray-700 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/10">Settings</a>
          <button type="button" (click)="finish()" class="rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95">Done</button>
        </div>
      } @else if (offer(); as o) {
        <p class="text-sm/6 font-medium text-primary-700 dark:text-primary-300">Step {{ stepNumber() }} of 3</p>
        <h1 class="mt-1 text-2xl/8 font-semibold text-gray-900 dark:text-white">
          @if (o.emoji) {<span aria-hidden="true">{{ o.emoji }} </span>}Set up {{ o.name }}
        </h1>
        @if (o.description) {
          <p class="mt-2 text-sm/6 text-gray-600 dark:text-gray-400">{{ o.description }}</p>
        }

        @switch (step()) {
          @case ('about') {
            <label for="assistant-name" class="mt-8 block text-sm/6 font-medium text-gray-900 dark:text-white">Name</label>
            <input
              id="assistant-name"
              type="text"
              maxlength="120"
              [ngModel]="name()"
              (ngModelChange)="name.set($event)"
              class="mt-2 block w-full rounded-2xl border-0 px-3 py-2 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset focus:ring-2 focus:ring-primary-500 dark:bg-gray-800 dark:text-white dark:ring-white/10"
            />
            <label for="assistant-about" class="mt-6 block text-sm/6 font-medium text-gray-900 dark:text-white">
              {{ o.aboutPrompt || 'What should your assistant know about you?' }}
            </label>
            <p id="assistant-about-help" class="text-sm/6 text-gray-600 dark:text-gray-400">Your role, the people you work with, what matters this term. Only you and your assistant see it.</p>
            <textarea
              id="assistant-about"
              rows="6"
              [attr.maxlength]="aboutMax"
              aria-describedby="assistant-about-help assistant-about-count"
              [ngModel]="about()"
              (ngModelChange)="about.set($event)"
              class="mt-2 block w-full rounded-2xl border-0 px-3 py-2 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset focus:ring-2 focus:ring-primary-500 dark:bg-gray-800 dark:text-white dark:ring-white/10"
            ></textarea>
            <p id="assistant-about-count" class="mt-1 text-right text-xs/5 text-gray-600 dark:text-gray-400">{{ about().length }} / {{ aboutMax }}</p>
          }
          @case ('sources') {
            <h2 class="mt-8 text-base/7 font-semibold text-gray-900 dark:text-white">What may it read?</h2>
            <p class="mb-4 text-sm/6 text-gray-600 dark:text-gray-400">Recommended sources are ticked. You can change these later.</p>
            @if (sourcesLoading()) {
              <div class="h-40 animate-pulse rounded-2xl bg-gray-200 motion-reduce:animate-none dark:bg-white/10" aria-hidden="true"></div>
              <p class="sr-only" role="status">Loading sources</p>
            } @else {
              <app-assistant-sources-picker [options]="options()" [(picks)]="picks" />
            }
          }
          @case ('brief') {
            <h2 class="mt-8 text-base/7 font-semibold text-gray-900 dark:text-white">When should your morning brief arrive?</h2>
            @if (hasBrief()) {
              <label for="assistant-brief-hour" class="sr-only">Brief time</label>
              <select
                id="assistant-brief-hour"
                [ngModel]="briefHour()"
                (ngModelChange)="briefHour.set(+$event)"
                class="mt-3 block w-48 rounded-2xl border-0 py-2 pl-3 pr-10 text-sm/6 text-gray-900 ring-1 ring-gray-300 ring-inset focus:ring-2 focus:ring-primary-500 dark:bg-gray-800 dark:text-white dark:ring-white/10"
              >
                @for (hour of hours; track hour) {
                  <option [value]="hour">{{ hourText(hour) }}</option>
                }
              </select>
            }
            <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-400">Times are in {{ timezone }}.</p>
            @if (o.schedules?.length) {
              <ul role="list" class="mt-4 flex flex-col gap-1 text-sm/6 text-gray-700 dark:text-gray-300">
                @for (s of o.schedules; track s.id ?? s.label) {
                  <li>
                    <span class="font-medium">{{ s.role === 'brief' ? 'Brief' : 'Check-in' }}:</span>
                    {{ s.role === 'brief' && hasBrief() ? cadence({ cadence: s.cadence, hourLocal: briefHour(), weekday: s.weekday }) : cadence(s) }}
                  </li>
                }
              </ul>
            } @else {
              <p class="mt-3 text-sm/6 text-gray-600 dark:text-gray-400">Your assistant has no schedules yet; it answers when you write to it.</p>
            }
          }
        }

        @if (error()) {
          <p role="alert" class="mt-6 rounded-2xl border border-state-danger-200 bg-state-danger-50 px-4 py-3 text-sm/6 text-state-danger-800 dark:border-state-danger-900 dark:bg-state-danger-900/20 dark:text-state-danger-300">
            {{ error() }}
          </p>
        }

        <div class="mt-8 flex items-center justify-between gap-3">
          @if (step() === 'about') {
            <a routerLink="/" class="rounded-full px-4 py-2 text-sm/6 font-semibold text-gray-700 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/10">Not now</a>
          } @else {
            <button type="button" (click)="back()" class="rounded-full px-4 py-2 text-sm/6 font-semibold text-gray-700 hover:bg-gray-100 dark:text-gray-300 dark:hover:bg-white/10">Back</button>
          }
          @if (step() === 'brief') {
            <button
              type="button"
              (click)="setUp()"
              [disabled]="saving()"
              class="rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-45"
            >
              {{ saving() ? 'Setting up…' : 'Set up' }}
            </button>
          } @else {
            <button
              type="button"
              (click)="next()"
              [disabled]="step() === 'sources' && sourcesLoading()"
              class="rounded-full bg-primary-accessible px-4 py-2 text-sm/6 font-semibold text-white hover:brightness-95 disabled:cursor-not-allowed disabled:opacity-45"
            >
              Next
            </button>
          }
        </div>
      } @else if (service.assistant()) {
        <p class="text-sm/6 text-gray-700 dark:text-gray-300">
          You already have an assistant. <a routerLink="/settings/assistant" class="font-semibold text-primary-700 underline dark:text-primary-300">Open its settings</a>.
        </p>
      } @else {
        <p class="text-sm/6 text-gray-700 dark:text-gray-300">No assistant is offered to you right now.</p>
      }
    </div>
  `,
})
export class AssistantSetupPage implements OnInit {
  protected readonly service = inject(PersonalAssistantService);
  protected readonly status = inject(ConnectorStatusService);
  protected readonly connectors = inject(UserConnectorsService);
  private readonly consent = inject(OAuthConsentService);
  private readonly threads = inject(ThreadsService);
  private readonly router = inject(Router);

  protected readonly aboutMax = ABOUT_USER_MAX;
  protected readonly hours = HOURS;
  protected readonly timezone = browserTimezone();

  protected readonly loading = signal(true);
  protected readonly loadError = signal<string | null>(null);
  protected readonly step = signal<Step>('about');
  protected readonly name = signal('');
  protected readonly about = signal('');
  protected readonly options = signal<SourceOption[]>([]);
  protected readonly picks = signal<Set<string>>(new Set());
  protected readonly sourcesLoading = signal(false);
  private sourcesLoaded = false;
  protected readonly briefHour = signal(7);
  protected readonly saving = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly done = signal<AssistantState | null>(null);

  protected readonly offer = computed(() => this.service.offer());
  protected readonly hasBrief = computed(() =>
    (this.offer()?.schedules ?? []).some(s => s.role === 'brief' && s.cadence !== 'interval'),
  );
  protected readonly stepNumber = computed(() => ({ about: 1, sources: 2, brief: 3, signins: 3 })[this.step()]);
  protected readonly signIns = computed(() => (this.done()?.access?.signIns ?? []).map(s => s.providerId));

  async ngOnInit(): Promise<void> {
    try {
      await this.service.load();
      const offer = this.offer();
      if (offer) {
        this.name.set(offer.name);
        this.briefHour.set(defaultBriefHour(offer));
      }
    } catch (err) {
      this.loadError.set(err instanceof Error ? err.message : 'Couldn’t load your assistant. Try again.');
    } finally {
      this.loading.set(false);
    }
  }

  protected hourText(hour: number): string {
    return hourLabel(hour);
  }

  protected cadence(s: Parameters<typeof cadenceLabel>[0]): string {
    return cadenceLabel(s);
  }

  protected async next(): Promise<void> {
    this.error.set(null);
    if (this.step() === 'about') {
      this.step.set('sources');
      await this.loadSources();
    } else if (this.step() === 'sources') {
      this.step.set('brief');
    }
  }

  protected back(): void {
    this.error.set(null);
    this.step.update(step => (step === 'brief' ? 'sources' : 'about'));
  }

  private async loadSources(): Promise<void> {
    if (this.sourcesLoaded) return;
    this.sourcesLoading.set(true);
    try {
      const listing = await this.service.sources();
      this.options.set(listing.sources);
      this.picks.set(initialPicks(listing.sources, 'setup'));
      this.sourcesLoaded = true;
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Couldn’t load your sources.');
    } finally {
      this.sourcesLoading.set(false);
    }
  }

  protected async setUp(): Promise<void> {
    const offer = this.offer();
    if (!offer) return;
    this.saving.set(true);
    this.error.set(null);
    try {
      const result = await this.service.setUp({
        blueprintId: offer.blueprintId,
        name: this.name().trim() || undefined,
        aboutUser: this.about(),
        sources: selectedRefs(this.options(), this.picks()),
        brief: this.hasBrief() ? { hourLocal: this.briefHour() } : undefined,
        timezone: this.timezone,
      });
      this.done.set(result);
      this.step.set('signins');
      const providers = (result.access?.signIns ?? []).map(s => s.providerId);
      if (providers.length) {
        this.connectors.ensureLoaded();
        void this.status.ensure(providers);
      }
      // The thread appears with its first post; refresh the list so it shows when it does.
      this.threads.refresh();
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Your assistant couldn’t be set up.');
    } finally {
      this.saving.set(false);
    }
  }

  /** The popup's completion marks the provider signed in (`ConnectorStatusService`). */
  protected signIn(providerId: string): void {
    void this.consent.startUserConsent(providerId);
  }

  protected finish(): void {
    void this.router.navigateByUrl('/');
  }
}
